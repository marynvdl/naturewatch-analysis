#!/usr/bin/env python3
"""The Stats Ledger tally COGs (Stats Ledger task 04): every column of stats/ledger.py, tallied on Batch.

Each column gets one float32 COG per 10 degree block at 0.01 degrees, under tallies/<column>/0.01/v1/blocks/, with a
JSON record beside it, then <column>.vrt and tally.json in the column folder. A block reads each sprout through a
block-sized VRT of the sprout's VRT, so a block the sprout does not reach reads as its nodata (or 0). The sums are
ledger.tally and the COGs ledger.write_tally. The cropland and mines columns apply the corrections snapshot their
recipes name. A block whose bands are all 0 writes only its record, and the column VRT reads it as 0.

  python stats/tallies.py plan                       blocks for each column, from the sprout VRTs and the Hansen tiles
  python stats/tallies.py submit --pilot E030S30,... [--approved]
  python stats/tallies.py submit [--approved]        every block; --groups 7,15 reruns those task groups
  python stats/tallies.py records [--pilot]          totals from the records written so far
  python stats/tallies.py pilotcheck                 the pilot blocks against the laptop windows of task 03
  python stats/tallies.py collect                    each column's VRT and tally.json, once every block has a record
  python stats/tallies.py check                      the window cells through each column's VRT

A pilot writes to the scratch prefix. Reads from the bucket on the laptop use a gcloud token held in the process.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "sprout"))

import buildings as batch  # noqa: E402  sprout/buildings.py: groups, bootstrap, batch_job, records
from buildings import gcs, gdal  # noqa: E402


def _ledger():
    spec = importlib.util.spec_from_file_location("ledger", HERE / "ledger.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["ledger"] = module
    spec.loader.exec_module(module)
    return module


ledger = _ledger()

CELL_DEG = 0.01
K = ledger.cell_pixels(CELL_DEG)
VERSION = "v1"
DTYPE = "float32"
BLOCK_DEG = 10
BLOCK_CELLS = round(BLOCK_DEG / CELL_DEG)
TALLIES = "gs://nature-watch-bucket/tallies/"
SCRATCH = "gs://nature-watch-bucket/scratch/tallies/"
WORK = ROOT / "data" / "tallies"
PILOT = ("E030S30", "E030S20", "E030S10", "E000N00", "E020N00")
TASKS = 40
PARALLEL = 8  # one external address a machine, and europe-west1 allows 8 (IN_USE_ADDRESSES)
SHAPE = {**batch.SHAPE, "machine": "n2-standard-2", "disk_gb": 30}
RECIPE_NAMES = (
    *(f"cropland-{year}-v4" for year in ledger.CROP_YEARS),
    "buildings-2023-v2", *ledger.KIND_RECIPES, *ledger.ANY_RECIPES, "hansen-gfc-2025-v1",
)
CODE_FILES = (
    "stats/tallies.py", "stats/ledger.py", "stats/cropland.py", "stats/requirements.txt", "cookbook/requirements.txt",
    "tiles/corrections.py",
    "sprout/buildings.py", "sprout/cropland.py", *(f"cookbook/recipes/{name}.yaml" for name in RECIPE_NAMES),
)
# The 2026 mine, added on 19 December 2026: every cell wholly inside it is all mine.
NEW_MINE = "f4bc91a5"


# --------------------------------------------------------------------------
# Pure helpers: no network. These are what the tests cover.
# --------------------------------------------------------------------------


def block_bounds(name: str) -> tuple[int, int, int, int]:
    west, south = batch.block_corner(name)
    return west, south, west + BLOCK_DEG, south + BLOCK_DEG


def hansen_block(tile: str) -> str:
    """The block of a Hansen tile: 20S_030E (named by its north-west corner) is E030S30."""
    lat, lon = tile.split("_")
    north = int(lat[:-1]) * (1 if lat[-1] == "N" else -1)
    west = int(lon[:-1]) * (1 if lon[-1] == "E" else -1)
    return batch.block_name(west, north - BLOCK_DEG)


def vrt_blocks(text: str) -> list[str]:
    """The 10 degree blocks a VRT's sources reach, from their DstRect and the VRT's GeoTransform."""
    root = ET.fromstring(text)
    left, dx, _, top, _, dy = (float(v) for v in root.findtext("GeoTransform").split(","))
    out = set()
    for rect in root.iter("DstRect"):
        x0, y0 = float(rect.get("xOff")), float(rect.get("yOff"))
        x1, y1 = x0 + float(rect.get("xSize")), y0 + float(rect.get("ySize"))
        west, east = left + x0 * dx, left + x1 * dx
        north, south = top + y0 * dy, top + y1 * dy
        for w in range(int(np.floor(west / BLOCK_DEG + 1e-9)) * BLOCK_DEG, int(np.ceil(east / BLOCK_DEG - 1e-9)) * BLOCK_DEG, BLOCK_DEG):
            for s in range(int(np.floor(south / BLOCK_DEG + 1e-9)) * BLOCK_DEG, int(np.ceil(north / BLOCK_DEG - 1e-9)) * BLOCK_DEG, BLOCK_DEG):
                out.add(batch.block_name(w, s))
    return sorted(out)


def column_prefix(column_id: str, pilot: bool) -> str:
    if pilot:
        return f"{SCRATCH}pilot/{column_id}/"
    return f"{TALLIES}{column_id}/{CELL_DEG}/{VERSION}/"


def block_object(column_id: str, block: str, suffix: str, pilot: bool) -> str:
    return gcs.gs_join(column_prefix(column_id, pilot), f"blocks/{block}.{suffix}")


WEIGHTS = {"cropland": 1.0, "buildings": 1.0, "hansen": 3.0}


def block_weight(columns_here: list[str]) -> float:
    """Rough work of one block: a cropland year and Buildings read 1.6 Gpx, Hansen two layers into 25 bands."""
    return 0.2 + sum(WEIGHTS.get(cid.split("-")[0], 0.3) for cid in columns_here)


def plan_groups(columns: dict[str, list[str]], blocks: list[str], count: int) -> list[list[str]]:
    by_block = {b: [cid for cid, names in columns.items() if b in names] for b in blocks}
    weights = {b: block_weight(cids) for b, cids in by_block.items()}
    return batch.groups(sorted(blocks), weights, count)


def input_vrt(source, bounds, dest: Path) -> Path | None:
    """A block-sized VRT of one input. None when Hansen has no tile here (`lossyear` reads as 0)."""
    west, south, east, north = bounds
    options = {"outputBounds": (west, south, east, north), "xRes": ledger.PIXEL, "yRes": ledger.PIXEL}
    if source[0] == "hansen":
        paths = ledger.hansen_sources(source[1], bounds)
        if not paths:
            return None
        gdal.BuildVRT(str(dest), paths, **options)
        return dest
    path = source[0] if source[0].startswith("/vsi") or not source[0].startswith("gs://") else ledger.vsi(source[0])
    src = gdal.Open(path)
    nodata = src.GetRasterBand(source[1]).GetNoDataValue()
    if nodata is not None:
        options.update(srcNodata=nodata, VRTNodata=nodata)
    gdal.BuildVRT(str(dest), [path], bandList=[source[1]], **options)
    return dest


def tally_block(column, files: dict, fixes: list | None) -> tuple[np.ndarray, int, int]:
    return ledger.tally(ledger.Reader(column, files, fixes), K)


def block_record(column, block: str, values: np.ndarray, size: int, seconds: float) -> dict:
    sums = values.sum(axis=(1, 2))
    return {
        "block": block,
        "column": column.id,
        "bytes": size,
        "bands": {name: float(total) for (name, _fn), total in zip(column.bands, sums)},
        "seconds": round(seconds, 1),
        "peak_memory_bytes": batch.peak_memory_bytes(),
        "written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def tally_vrt_text(column, blocks: list[str]) -> str:
    """Float32 bands over the global 0.01 degree grid. No nodata: a block without a COG reads as 0."""
    width, height = round(360 / CELL_DEG), round(180 / CELL_DEG)
    srs = ledger.corrections.wgs84().ExportToWkt()
    lines = [
        f'<VRTDataset rasterXSize="{width}" rasterYSize="{height}">',
        f"  <SRS>{srs}</SRS>",
        f"  <GeoTransform>{ledger.ORIGIN_X}, {CELL_DEG}, 0, {ledger.ORIGIN_Y}, 0, {-CELL_DEG}</GeoTransform>",
        "  <Metadata>",
        f'    <MDI key="column">{column.id}</MDI>',
        f'    <MDI key="cell_deg">{CELL_DEG}</MDI>',
        '    <MDI key="units">km2</MDI>',
        "  </Metadata>",
    ]
    for i, (name, _fn) in enumerate(column.bands, start=1):
        lines += [f'  <VRTRasterBand dataType="Float32" band="{i}">', f"    <Description>{name}</Description>"]
        for block in blocks:
            west, _south, _east, north = block_bounds(block)
            x = round((west - ledger.ORIGIN_X) / CELL_DEG)
            y = round((ledger.ORIGIN_Y - north) / CELL_DEG)
            lines += [
                "    <SimpleSource>",
                f'      <SourceFilename relativeToVRT="1">blocks/{block}.tif</SourceFilename>',
                f"      <SourceBand>{i}</SourceBand>",
                f'      <SrcRect xOff="0" yOff="0" xSize="{BLOCK_CELLS}" ySize="{BLOCK_CELLS}"/>',
                f'      <DstRect xOff="{x}" yOff="{y}" xSize="{BLOCK_CELLS}" ySize="{BLOCK_CELLS}"/>',
                "    </SimpleSource>",
            ]
        lines.append("  </VRTRasterBand>")
    lines.append("</VRTDataset>")
    return "\n".join(lines) + "\n"


BAND_MEANING = {
    "valid": "km2 of pixels that are not nodata",
    "crops": "km2 of cropland pixels",
    "built": "sum of building share x pixel km2",
    "any": "km2 of pixels with any source",
}


def band_meaning(column, name: str) -> str:
    if name in BAND_MEANING:
        return BAND_MEANING[name]
    if name.startswith("loss_"):
        return f"km2 of pixels lost in {name[5:]} where treecover2000 is at least the recipe's threshold"
    first, _, kind = name.partition("_")
    return f"km2 of pixels whose {first} is {kind}"


def manifest(column, blocks: list[str], records: dict, code: str, snapshot: dict | None) -> dict:
    return {
        "column": column.id,
        "sources": {name: list(source) for name, source in column.sources.items()},
        "cell_deg": CELL_DEG,
        "grid": {"origin": [ledger.ORIGIN_X, ledger.ORIGIN_Y], "pixel_deg": ledger.PIXEL, "cell_pixels": K},
        "dtype": DTYPE,
        "units": "km2",
        "method": ledger.METHOD_ID,
        "bands": [{"name": name, "sums": band_meaning(column, name)} for name, _fn in column.bands],
        "corrections": snapshot,
        "code": code,
        "blocks": blocks,
        "blocks_with_data": sorted(b for b in blocks if records[b]["bytes"]),
        "bytes": sum(records[b]["bytes"] for b in blocks),
        "totals_km2": {name: sum(records[b]["bands"][name] for b in blocks) for name, _fn in column.bands},
    }


# --------------------------------------------------------------------------
# Batch task
# --------------------------------------------------------------------------


def snapshot_of(column) -> tuple[dict, str] | None:
    """The corrections block the column's recipe names, and the snapshot's text."""
    if column.corrections is None:
        return None
    item = ledger.load(column.corrections)["corrections"]
    text = gcs.vsi_read_text(gcs.gs_to_vsi(item["path"]))
    if text is None:
        raise SystemExit(f"cannot read {item['path']}")
    return {"path": item["path"], "sha256": item["sha256"]}, text


def fixes_of(column) -> list | None:
    found = snapshot_of(column)
    if found is None:
        return None
    item, text = found
    return ledger.column_fixes(column, text, item["sha256"])


def run_task(plan: dict, work: Path) -> None:
    if os.environ.get(gcs.BATCH_ENV) != "1":
        raise SystemExit("This runs as a Batch task in europe-west1. From this computer: python stats/tallies.py submit ...")
    work.mkdir(parents=True, exist_ok=True)
    gdal.SetCacheMax(256 * 1024 * 1024)
    pilot = plan["pilot"]
    columns = {c.id: c for c in ledger.all_columns()}
    fixes = {}
    index = int(os.environ.get("BATCH_TASK_INDEX", "0"))
    for block in plan["groups"][index]:
        bounds = block_bounds(block)
        for cid, names in plan["columns"].items():
            if block not in names:
                continue
            column = columns[cid]
            data = block_object(cid, block, "tif", pilot)
            record_path = block_object(cid, block, "json", pilot)
            if batch.is_complete(batch.read_record(record_path), data):
                print(f"skip {cid} {block}: already written", flush=True)
                continue
            if cid not in fixes:
                fixes[cid] = fixes_of(column)
            started = time.perf_counter()
            files = {}
            for name, source in column.sources.items():
                files[name] = input_vrt(source, bounds, work / f"{cid}--{name}.vrt")
            size = 0
            if any(path is None for path in files.values()):
                values = np.zeros((len(column.bands), BLOCK_CELLS, BLOCK_CELLS))
            else:
                values, _r, _c = tally_block(column, files, fixes[cid])
            if values.any():
                local = work / f"{cid}-{block}.tif"
                size = ledger.write_tally(values, *_cell_origin(block), K, [n for n, _ in column.bands], local, DTYPE)
                upload(local, data)
                local.unlink()
            record = block_record(column, block, values, size, time.perf_counter() - started)
            gcs.vsi_write_text(gcs.gs_to_vsi(record_path), json.dumps(record, indent=1) + "\n")
            print(json.dumps(record), flush=True)


def upload(local: Path, dest: str, tries: int = 4) -> None:
    """batch.upload, retried: on 19 December two tasks failed once on `MkdirRecursive` in the bucket."""
    for attempt in range(1, tries + 1):
        try:
            batch.upload(local, dest)
            return
        except RuntimeError as error:
            if attempt == tries:
                raise
            print(f"upload {dest} failed ({error}); retry {attempt}", flush=True)
            time.sleep(5 * attempt)


def _cell_origin(block: str) -> tuple[int, int]:
    west, _s, _e, north = block_bounds(block)
    return ledger.pixel_row(north) // K, ledger.pixel_col(west) // K


# --------------------------------------------------------------------------
# Laptop: plan, submit, records, pilot check, collect, check
# --------------------------------------------------------------------------


def gcloud_text(args: list[str]) -> str:
    return subprocess.run(["gcloud", *args, f"--project={gcs.PROJECT}"], check=True, text=True, capture_output=True).stdout


def column_blocks() -> dict[str, list[str]]:
    """Each column's blocks: those its sprout VRT reaches, or for Hansen those with a `lossyear` tile."""
    out = {}
    for column in ledger.all_columns():
        source = next(iter(column.sources.values()))
        if source[0] == "hansen":
            seed = ledger.load("hansen-gfc-2025-v1")["seed"]
            pattern = seed["path"] + seed["object"].format(layer="lossyear", tile="*")
            tiles = [line.rsplit("_", 2) for line in gcloud_text(["storage", "ls", pattern]).split()]
            out[column.id] = sorted({hansen_block(f"{parts[-2]}_{parts[-1][:4]}") for parts in tiles})
        else:
            out[column.id] = vrt_blocks(gcloud_text(["storage", "cat", source[0]]))
    return out


def make_plan(pilot: list[str] | None) -> dict:
    cached = WORK / "columns.json"
    if cached.exists():
        columns = json.loads(cached.read_text())
    else:
        columns = column_blocks()
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_text(json.dumps(columns, indent=1) + "\n")
    code = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, text=True, capture_output=True).stdout.strip()
    if pilot:
        for name in pilot:
            batch.block_corner(name)
        here = {cid: [b for b in pilot if b in names] for cid, names in columns.items()}
        return {"pilot": True, "groups": [list(pilot)], "columns": here, "code": code}
    blocks = sorted({b for names in columns.values() for b in names})
    return {"pilot": False, "groups": plan_groups(columns, blocks, TASKS), "columns": columns, "code": code}


def job_config(prefix: str, tasks: int) -> dict:
    config = batch.batch_job(prefix, tasks, "stats/tallies.py", CODE_FILES, PARALLEL, SHAPE)
    install = (
        "apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-pip\n"
        "python3 -m pip install -q --break-system-packages -r /tmp/in/stats/requirements.txt -r /tmp/in/cookbook/requirements.txt\n"
    )
    command = "python3 /tmp/in/stats/tallies.py run --plan /tmp/in/plan.json --work /tmp/work\n"
    container = config["taskGroups"][0]["taskSpec"]["runnables"][0]["container"]
    container["commands"] = ["-c", "set -eu\n" + batch.bootstrap(prefix, CODE_FILES) + install + command]
    return config


def command_plan() -> None:
    plan = make_plan(None)
    sizes = [len(g) for g in plan["groups"]]
    per_column = {cid: len(names) for cid, names in plan["columns"].items()}
    print(json.dumps({"blocks": sum(sizes), "tasks": len(sizes), "column_blocks": sum(per_column.values()), "per_column": per_column}, indent=1))


def command_submit(pilot: list[str] | None, approved: bool, only: list[int] | None = None) -> None:
    plan = make_plan(pilot)
    if only:
        # A rerun of chosen task groups of the full plan. The columns stay whole, for collect.
        if pilot:
            raise SystemExit("--groups is for the full plan")
        plan["groups"] = [plan["groups"][i] for i in only]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
    name = f"tallies-{CELL_DEG}-{VERSION}{'-pilot' if pilot else ''}{'-rerun' if only else ''}-{stamp}".replace(".", "")
    prefix = f"{SCRATCH}jobs/{name}/"
    config = job_config(prefix, len(plan["groups"]))
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "plan.json").write_text(json.dumps(plan) + "\n")
    (WORK / "recipe.json").write_text(json.dumps({"cell_deg": CELL_DEG, "version": VERSION, "tallies": TALLIES}) + "\n")
    config_path = WORK / f"{name}.json"
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    sizes = [len(g) for g in plan["groups"]]
    print(f"job {name}: {len(sizes)} task(s), {sum(sizes)} blocks, {sum(len(v) for v in plan['columns'].values())} column blocks, "
          f"spot {SHAPE['machine']}, {min(len(sizes), PARALLEL)} at a time, code {plan['code'][:7]}")
    print(f"status: gcloud batch jobs describe {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"tasks:  gcloud batch tasks list --job={name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"cancel: gcloud batch jobs delete {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"output: {SCRATCH + 'pilot/' if pilot else TALLIES}<column>/...")
    if not approved:
        print("not submitted: pass --approved once the cost is approved")
        return
    for relative in CODE_FILES:
        gcs.upload_with_gcloud(ROOT / relative, prefix + "code/" + relative)
    for path in (WORK / "recipe.json", WORK / "plan.json"):
        gcs.upload_with_gcloud(path, prefix + "code/" + path.name)
    gcs.gcloud(["batch", "jobs", "submit", name, f"--location={gcs.REGION}", f"--config={config_path}"])
    print(f"submitted {name}", flush=True)


def fetch_all_records(pilot: bool) -> dict[str, dict[str, dict]]:
    out = {}
    for column in ledger.all_columns():
        prefix = gcs.gs_join(column_prefix(column.id, pilot), "blocks/")
        out[column.id] = batch.fetch_records(prefix, WORK / "records" / ("pilot" if pilot else "full") / column.id)
    return out


def command_records(pilot: bool) -> dict:
    records = fetch_all_records(pilot)
    flat = [r for by_block in records.values() for r in by_block.values()]
    summary = {
        "column_blocks": len(flat),
        "with_data": sum(1 for r in flat if r["bytes"]),
        "bytes": sum(r["bytes"] for r in flat),
        "seconds": round(sum(r["seconds"] for r in flat), 1),
        "seconds_max": max((r["seconds"] for r in flat), default=0),
        "peak_memory_bytes_max": max((r["peak_memory_bytes"] for r in flat), default=0),
        "per_column": {cid: {"blocks": len(v), "bytes": sum(r["bytes"] for r in v.values()),
                             "seconds": round(sum(r["seconds"] for r in v.values()), 1)} for cid, v in records.items()},
    }
    print(json.dumps(summary, indent=1))
    return summary


def expected_window(window, column, cached: dict) -> np.ndarray:
    """The laptop tally of task 03 at 0.01 degrees, with the mines corrections applied here."""
    if column.corrections and column.fixes_year is None:
        key = (window.name, column.id)
        if key not in cached:
            item = ledger.load(column.corrections)["corrections"]
            local = WORK / "corrections" / f"{column.corrections}.geojson"
            if not local.exists():
                local.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run(["gcloud", "storage", "cp", item["path"], str(local)], check=True, capture_output=True)
            fixes = ledger.column_fixes(column, local.read_text(), item["sha256"])
            cached[key] = ledger.tally(ledger.reader_for(window.name, column, fixes), K)[0]
        return cached[key]
    path = ledger.DATA / "tallies" / f"{CELL_DEG}" / window.name / f"{column.id}-float32.tif"
    return gdal.Open(str(path)).ReadAsArray().astype(np.float64).reshape(len(column.bands), -1, round((window.east - window.west) / CELL_DEG))


def read_cells(paths: list[str], bounds, bands: int) -> np.ndarray:
    """The 0.01 degree cells over the bounds from tally COGs or a VRT. Where none is, 0."""
    west, south, east, north = bounds
    shape = (bands, round((north - south) / CELL_DEG), round((east - west) / CELL_DEG))
    if not paths:
        return np.zeros(shape)
    ds = gdal.BuildVRT("", paths, outputBounds=bounds, xRes=CELL_DEG, yRes=CELL_DEG)
    return ds.ReadAsArray().astype(np.float64).reshape(shape)


def compare(window, column, got: np.ndarray, want: np.ndarray) -> list[dict]:
    bad = []
    for i, (name, _fn) in enumerate(column.bands):
        for r, c in zip(*np.nonzero(~np.vectorize(ledger.agrees)(got[i], want[i]))):
            bad.append({"window": window.name, "column": column.id, "band": name, "cell": [int(r), int(c)],
                        "got": float(got[i, r, c]), "want": float(want[i, r, c])})
    return bad


def new_mine_check(paths: list[str]) -> dict:
    column = next(c for c in ledger.all_columns() if c.id == "mines-2026-10-v1")
    local = WORK / "corrections" / f"{column.corrections}.geojson"
    feature = next(f for f in json.loads(local.read_text())["features"] if f["id"].startswith(NEW_MINE))
    shape = ledger.polygonal(ledger.shapely.geometry.shape(feature["geometry"]))
    cov = ledger.cover(shape, K)
    west, south, east, north = (float(v) for v in shape.bounds)
    bounds = (np.floor(west / CELL_DEG) * CELL_DEG, np.floor(south / CELL_DEG) * CELL_DEG,
              np.ceil(east / CELL_DEG) * CELL_DEG, np.ceil(north / CELL_DEG) * CELL_DEG)
    bounds = tuple(round(v, 2) for v in bounds)
    cells = read_cells(paths, bounds, 1)[0]
    r0, c0 = ledger.pixel_row(bounds[3]) // K, ledger.pixel_col(bounds[0]) // K
    bad = []
    for row, col in cov.interior:
        full = float(ledger.row_areas(int(row) * K, K).sum() * K)
        got = float(cells[row - r0, col - c0])
        if not ledger.agrees(got, full):
            bad.append({"cell": [int(row), int(col)], "got": got, "full": full})
    return {"interior_cells": len(cov.interior), "failures": bad}


def window_check(source: str) -> dict:
    """Every column over the three windows of task 03. source: pilot COGs, or the column VRTs."""
    ledger.authorize()
    # A read from the bucket can come back short (19 December pilot check): retry it.
    gdal.SetConfigOption("GDAL_HTTP_MAX_RETRY", "5")
    gdal.SetConfigOption("GDAL_HTTP_RETRY_DELAY", "2")
    cached = {}
    out = {"failures": [], "cells": 0}
    for column in ledger.all_columns():
        for window in ledger.WINDOWS:
            if source == "pilot":
                paths = [gcs.gs_to_vsi(block_object(column.id, b, "tif", True)) for b in PILOT]
                paths = [p for p in paths if gdal.VSIStatL(p) is not None]
            else:
                paths = [gcs.gs_to_vsi(gcs.gs_join(column_prefix(column.id, False), f"{column.id}.vrt"))]
            got = read_cells(paths, window.bounds, len(column.bands))
            want = expected_window(window, column, cached)
            out["failures"] += compare(window, column, got, want)
            out["cells"] += got.size
        print(f"{column.id}: {len(out['failures'])} failures so far", flush=True)
    mines = "mines-2026-10-v1"
    if source == "pilot":
        paths = [gcs.gs_to_vsi(block_object(mines, b, "tif", True)) for b in PILOT]
        paths = [p for p in paths if gdal.VSIStatL(p) is not None]
    else:
        paths = [gcs.gs_to_vsi(gcs.gs_join(column_prefix(mines, False), f"{mines}.vrt"))]
    out["new_mine"] = new_mine_check(paths)
    return out


def command_pilotcheck() -> None:
    result = window_check("pilot")
    # Each record's totals against its COG's cells.
    records = fetch_all_records(True)
    totals_bad = []
    for column in ledger.all_columns():
        for block, record in records[column.id].items():
            if not record["bytes"]:
                continue
            path = gcs.gs_to_vsi(block_object(column.id, block, "tif", True))
            cells = gdal.Open(path).ReadAsArray().astype(np.float64).reshape(len(column.bands), -1)
            for i, (name, _fn) in enumerate(column.bands):
                if not ledger.agrees(float(cells[i].sum()), record["bands"][name]):
                    totals_bad.append({"column": column.id, "block": block, "band": name,
                                       "cells": float(cells[i].sum()), "record": record["bands"][name]})
    result["record_totals_failures"] = totals_bad
    result["records"] = command_records(True)
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "pilotcheck.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({"window_failures": len(result["failures"]), "cells": result["cells"],
                      "new_mine": {"interior_cells": result["new_mine"]["interior_cells"],
                                   "failures": len(result["new_mine"]["failures"])},
                      "record_totals_failures": len(totals_bad)}, indent=1))


def command_collect() -> None:
    plan = json.loads((WORK / "plan.json").read_text())
    if plan["pilot"]:
        raise SystemExit("the last plan was a pilot")
    records = fetch_all_records(False)
    missing = {cid: sorted(set(names) - set(records[cid])) for cid, names in plan["columns"].items()}
    missing = {cid: names for cid, names in missing.items() if names}
    if missing:
        raise SystemExit(f"blocks without a record: {json.dumps(missing)}")
    ledger.authorize()
    for column in ledger.all_columns():
        blocks = plan["columns"][column.id]
        with_data = sorted(b for b in blocks if records[column.id][b]["bytes"])
        found = snapshot_of(column)
        body = manifest(column, blocks, records[column.id], plan["code"], found[0] if found else None)
        folder = WORK / "collect" / column.id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{column.id}.vrt").write_text(tally_vrt_text(column, with_data))
        (folder / "tally.json").write_text(json.dumps(body, indent=1) + "\n")
        for path in sorted(folder.iterdir()):
            gcs.upload_with_gcloud(path, column_prefix(column.id, False) + path.name)
        print(f"{column.id}: {len(with_data)} of {len(blocks)} blocks with data, {body['bytes']:,} bytes", flush=True)


def command_check() -> None:
    result = window_check("vrt")
    (WORK / "check.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({"window_failures": len(result["failures"]), "cells": result["cells"],
                      "new_mine": {"interior_cells": result["new_mine"]["interior_cells"],
                                   "failures": len(result["new_mine"]["failures"])}}, indent=1))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("plan", "submit", "run", "records", "pilotcheck", "collect", "check"))
    parser.add_argument("--pilot", nargs="?", const=",".join(PILOT), help="pilot blocks, comma separated")
    parser.add_argument("--approved", action="store_true")
    parser.add_argument("--groups", help="submit: only these task groups of the full plan, comma separated")
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--work", type=Path, default=Path("/tmp/work"))
    # run is called with --recipe by the shared bootstrap's job layout; it is not needed here.
    parser.add_argument("--recipe", type=Path)
    args = parser.parse_args()
    pilot = args.pilot.split(",") if args.pilot else None
    if args.command == "plan":
        command_plan()
    elif args.command == "submit":
        command_submit(pilot, args.approved, [int(i) for i in args.groups.split(",")] if args.groups else None)
    elif args.command == "run":
        run_task(json.loads(args.plan.read_text()), args.work)
    elif args.command == "records":
        command_records(bool(pilot))
    elif args.command == "pilotcheck":
        command_pilotcheck()
    elif args.command == "collect":
        command_collect()
    else:
        command_check()


if __name__ == "__main__":
    main()
