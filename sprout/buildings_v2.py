#!/usr/bin/env python3
"""The Buildings 2023 sprout, version 2: sprout v1 with Google's speckle rule applied once.

The recipe is cookbook/recipes/buildings-2023-v2.yaml. Each v1 block with a COG gives one v2 block with the same
grid, bands and options. A block is read from the v1 VRT in strips, with seed_radius_cells more on every side, so a
seed in the next block counts, and buildings/speckle.py speckle_rule is applied. TEMPO cells and the source band
are as in v1. Each block writes its COG, then a JSON record, so a rerun skips finished blocks.

  python sprout/buildings_v2.py plan                                  blocks and tasks, from the v1 records
  python sprout/buildings_v2.py window kongoussi-window ...           a task 04 window cut, cleaned from the v1 VRT
  python sprout/buildings_v2.py submit --pilot W010N10,E020N00,E000N20 [--approved]
  python sprout/buildings_v2.py submit [--approved]                   every block
  python sprout/buildings_v2.py records [--pilot]                     totals from the records written so far
  python sprout/buildings_v2.py pilotcheck                            pilot blocks against the windows and the v1 VRT
  python sprout/buildings_v2.py collect                               the VRT and STAC files, after every block has a record
  python sprout/buildings_v2.py check [--pilot]                       the comparison boxes, as sprout/buildings.py check

A pilot writes to the scratch prefix. The full run writes to sprout.path/blocks/.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.append(str(ROOT / "buildings"))  # after sprout/, so `cropland` stays sprout/cropland.py

import buildings as v1  # noqa: E402  sprout/buildings.py
from buildings import gcs, gdal  # noqa: E402
from speckle import SHARE_NODATA, SHARE_SCALE, SOURCE_GOOGLE, speckle_rule  # noqa: E402  buildings/speckle.py

DEFAULT_RECIPE = ROOT / "cookbook" / "recipes" / "buildings-2023-v2.yaml"
WORK = ROOT / "data" / "buildings" / "sprout-v2"
WINDOWS = ROOT / "data" / "buildings" / "tiles" / "sprout"
CODE_FILES = ("sprout/buildings_v2.py", "sprout/buildings.py", "sprout/cropland.py", "buildings/speckle.py")
TASKS = 48
PARALLEL = 16  # 32 CPUs across all regions (CPUS_ALL_REGIONS), two a machine
SOURCE_TEMPO = 2
SHAPE = {**v1.SHAPE, "machine": "n2-standard-2", "disk_gb": 30}


# --------------------------------------------------------------------------
# Pure helpers: no network. These are what the tests cover.
# --------------------------------------------------------------------------


def speckle_settings(recipe: dict) -> tuple[float, float, int]:
    rule = recipe["sprout"]["google_speckle"]
    return rule["floor"], rule["seed_share"], int(rule["seed_radius_cells"])


def clean_rows(ds, col0: int, row0: int, cols: int, rows: int, floor: float, seed: float, radius: int) -> dict:
    """Cells [row0, row0 + rows) × [col0, col0 + cols) of a two-band sprout dataset, with speckle_rule applied to a
    read `radius` cells wider on every side, cut at the dataset's edge. Returns share, source and counts."""
    width, height = ds.RasterXSize, ds.RasterYSize
    c0, c1 = max(0, col0 - radius), min(width, col0 + cols + radius)
    r0, r1 = max(0, row0 - radius), min(height, row0 + rows + radius)
    share_wide = ds.GetRasterBand(1).ReadAsArray(c0, r0, c1 - c0, r1 - r0)
    source_wide = ds.GetRasterBand(2).ReadAsArray(c0, r0, c1 - c0, r1 - r0)
    inner = (slice(row0 - r0, row0 - r0 + rows), slice(col0 - c0, col0 - c0 + cols))
    share, source = share_wide[inner], source_wide[inner]
    if ((source_wide == SOURCE_GOOGLE) & (share_wide != SHARE_NODATA)).any():
        floored = speckle_rule(share, source, floor)  # the floor alone looks at no neighbour: for the counts
        cleaned = speckle_rule(share_wide, source_wide, floor, seed, radius)[inner]
    else:
        floored = cleaned = share.copy()
    return {"share": cleaned, "source": source, "counts": counts(share, source, cleaned, floored)}


def counts(before: np.ndarray, source: np.ndarray, after: np.ndarray, floored: np.ndarray) -> dict:
    """Google and TEMPO cells, built cells and share sums before and after, and what the floor and the seed set to 0."""
    valid = before != SHARE_NODATA
    google = valid & (source == SOURCE_GOOGLE)
    tempo = valid & (source == SOURCE_TEMPO)
    return {
        "google_cells": int(google.sum()),
        "tempo_cells": int(tempo.sum()),
        "google_built_v1": int((google & (before > 0)).sum()),
        "google_built": int((google & (after > 0)).sum()),
        "tempo_built": int((tempo & (after > 0)).sum()),
        "google_floor_zeroed": int((google & (before > 0) & (floored == 0)).sum()),
        "google_seed_zeroed": int((google & (floored > 0) & (after == 0)).sum()),
        "google_share_sum_v1": round(float(before[google].sum(dtype=np.int64)) / SHARE_SCALE, 3),
        "google_share_sum": round(float(after[google].sum(dtype=np.int64)) / SHARE_SCALE, 3),
        "tempo_share_sum": round(float(after[tempo].sum(dtype=np.int64)) / SHARE_SCALE, 3),
        "tempo_changed": int((tempo & (after != before)).sum()),
    }


def plan_groups(records: dict[str, dict], count: int) -> list[list[str]]:
    """Every v1 block, in tasks of about equal work: each block reads its whole grid, and a dense block more bytes."""
    weights = {name: 1.0 + record.get("bytes", 0) / 1e8 for name, record in records.items()}
    return v1.groups(sorted(records), weights, count)


# --------------------------------------------------------------------------
# Batch task
# --------------------------------------------------------------------------


def v1_vrt(recipe: dict) -> str:
    return gcs.gs_to_vsi(recipe["sprout"]["from"])


def build_block(recipe: dict, record: dict, ds, work: Path) -> dict:
    """Write work/<block>.tif from the v1 dataset (the global grid). Returns the counts and the COG path."""
    block = record["block"]
    floor, seed, radius = speckle_settings(recipe)
    west, cell, _, north, _, _ = record["transform"]
    cols, rows = record["width"], record["height"]
    col0 = round((west - recipe["grid"]["origin"][0]) / cell)
    row0 = round((recipe["grid"]["origin"][1] - north) / cell)
    raw = work / f"{block}.raw.tif"
    out = gdal.GetDriverByName("GTiff").Create(
        str(raw), cols, rows, 2, gdal.GDT_Byte, ["TILED=YES", "BLOCKXSIZE=512", "BLOCKYSIZE=512", "COMPRESS=DEFLATE", "ZLEVEL=1"]
    )
    out.SetGeoTransform(tuple(record["transform"]))
    out.SetProjection(gcs.srs_wkt(recipe["grid"]["crs"]))
    total: dict = {}
    for r in range(0, rows, v1.STRIP):
        n = min(v1.STRIP, rows - r)
        result = clean_rows(ds, col0, row0 + r, cols, n, floor, seed, radius)
        out.GetRasterBand(1).WriteArray(result["share"], 0, r)
        out.GetRasterBand(2).WriteArray(result["source"], 0, r)
        v1.add_counts(total, result["counts"])
        print(f"{block} rows {r + n}/{rows}", flush=True)
    nodata = recipe["sprout"]["bands"]["share"]["nodata"]
    for index, label in ((1, "share"), (2, "source")):
        out.GetRasterBand(index).SetDescription(label)
        out.GetRasterBand(index).SetNoDataValue(nodata)
    out.SetMetadata({"version": recipe["sprout"]["id"], "share_scale": str(recipe["sprout"]["bands"]["share"]["scale"]),
                     "google_speckle": json.dumps(recipe["sprout"]["google_speckle"])})
    out = None
    comp = recipe["sprout"]["compression"]
    cog = work / f"{block}.tif"
    gdal.Translate(
        str(cog), str(raw),
        options=gdal.TranslateOptions(format="COG", creationOptions=[
            f"COMPRESS={comp['method'].upper()}", f"LEVEL={comp['level']}", "PREDICTOR=NO",
            f"BLOCKSIZE={comp['blocksize']}", "OVERVIEWS=NONE", "NUM_THREADS=2",
        ]),
    )
    raw.unlink()
    return {"counts": total, "cog": cog}


def run_task(recipe: dict, plan: dict, work: Path) -> None:
    if os.environ.get(gcs.BATCH_ENV) != "1":
        raise SystemExit("This runs as a Batch task in europe-west1. From this computer: python sprout/buildings_v2.py submit ...")
    work.mkdir(parents=True, exist_ok=True)
    gdal.SetCacheMax(256 * 1024 * 1024)
    pilot = plan["pilot"]
    ds = gdal.Open(v1_vrt(recipe))
    index = int(os.environ.get("BATCH_TASK_INDEX", "0"))
    for block in plan["groups"][index]:
        source = plan["v1"][block]
        data = v1.block_object(recipe, block, "tif", pilot)
        record_path = v1.block_object(recipe, block, "json", pilot)
        if v1.is_complete(v1.read_record(record_path), data):
            print(f"skip {block}: already written", flush=True)
            continue
        started = time.perf_counter()
        size, built = 0, {"counts": {}}
        if source["bytes"]:
            built = build_block(recipe, source, ds, work)
            size = built["cog"].stat().st_size
            v1.upload(built["cog"], data)
            built["cog"].unlink()
        record = {
            "block": block,
            "bytes": size,
            "width": source["width"],
            "height": source["height"],
            "transform": source["transform"],
            "v1_bytes": source["bytes"],
            **built["counts"],
            "seconds": round(time.perf_counter() - started, 1),
            "peak_memory_bytes": v1.peak_memory_bytes(),
            "written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        gcs.vsi_write_text(gcs.gs_to_vsi(record_path), json.dumps(record, indent=1) + "\n")
        print(json.dumps(record), flush=True)


# --------------------------------------------------------------------------
# Laptop: plan, window, submit, records, collect, check
# --------------------------------------------------------------------------


def v1_records(recipe: dict) -> dict[str, dict]:
    prefix = gcs.gs_join(recipe["sprout"]["from"].rsplit("/", 1)[0] + "/", "blocks/")
    return v1.fetch_records(prefix, WORK / "v1-records")


def make_plan(recipe: dict, pilot: list[str] | None, tasks: int = TASKS) -> dict:
    records = v1_records(recipe)
    if pilot:
        missing = [name for name in pilot if name not in records]
        if missing:
            raise SystemExit(f"no v1 record for {missing}")
        return {"pilot": True, "groups": [pilot], "v1": {name: records[name] for name in pilot}}
    keep = ("block", "bytes", "width", "height", "transform")
    slim = {name: {k: r[k] for k in keep} for name, r in records.items()}
    return {"pilot": False, "groups": plan_groups(slim, tasks), "v1": slim}


def command_plan(recipe: dict) -> dict:
    plan = make_plan(recipe, None)
    sizes = [len(g) for g in plan["groups"]]
    with_cog = sum(1 for r in plan["v1"].values() if r["bytes"])
    print(f"{sum(sizes)} blocks ({with_cog} with a v1 COG), {len(sizes)} tasks of {min(sizes)}–{max(sizes)} blocks")
    return plan


def command_window(recipe: dict, name: str) -> dict:
    """Clean a task 04 window cut's extent from the v1 VRT and compare it with the cut cleaned by the tiles' flow.

    The tiles' flow (buildings/tiles.py cleaned_path) applies the rule to the cut alone, so its seeds stop at the
    cut's edge. Cells at least seed_radius_cells inside the cut see every seed in both, and must be equal."""
    floor, seed, radius = speckle_settings(recipe)
    cut_path = WINDOWS / f"{name}.tif"
    cleaned_path = WINDOWS / f"{name}-gfloor{floor:g}-gseed{seed:g}.tif"
    cut = gdal.Open(str(cut_path))
    west, cell, _, north, _, _ = cut.GetGeoTransform()
    cols, rows = cut.RasterXSize, cut.RasterYSize
    col0, row0 = round((west + 180) / cell), round((90 - north) / cell)
    v1.authorise_reads()
    gdal.SetConfigOption("CPL_VSIL_NETWORK_STATS_ENABLED", "YES")
    gdal.NetworkStatsReset()
    started = time.perf_counter()
    vrt = gdal.Open(v1.https(recipe["sprout"]["from"]))
    result = clean_rows(vrt, col0, row0, cols, rows, floor, seed, radius)
    stats = json.loads(gdal.NetworkStatsGetAsSerializedJSON() or "{}")
    downloaded = stats.get("methods", {}).get("GET", {}).get("downloaded_bytes", 0)
    share_v1 = cut.GetRasterBand(1).ReadAsArray()
    source_v1 = cut.GetRasterBand(2).ReadAsArray()
    reference = speckle_rule(share_v1, source_v1, floor, seed, radius)
    stored = None
    if cleaned_path.exists():
        stored_ds = gdal.Open(str(cleaned_path))
        stored = stored_ds.GetRasterBand(1).ReadAsArray()
        stored_ds = None
    inner = (slice(radius, rows - radius), slice(radius, cols - radius))
    dest = WINDOWS / f"{name}-v2.tif"
    out = gdal.GetDriverByName("GTiff").CreateCopy(str(dest), cut, options=["COMPRESS=DEFLATE", "TILED=YES"])
    out.GetRasterBand(1).WriteArray(result["share"])
    out = None
    return {
        "window": name,
        "cells": [cols, rows],
        "v1_cut_equals_vrt": bool((share_v1 == vrt.GetRasterBand(1).ReadAsArray(col0, row0, cols, rows)).all()),
        "source_unchanged": bool((result["source"] == source_v1).all()),
        "inner_cells": int(reference[inner].size),
        "inner_differ_from_rule_on_cut": int((result["share"][inner] != reference[inner]).sum()),
        "inner_differ_from_stored_cleaned": None if stored is None else int((result["share"][inner] != stored[inner]).sum()),
        "outer_differ_from_rule_on_cut": int((result["share"] != reference).sum()) - int((result["share"][inner] != reference[inner]).sum()),
        "bytes_read": downloaded,
        "seconds": round(time.perf_counter() - started, 1),
        "v2_cut": str(dest.relative_to(ROOT)),
        **result["counts"],
    }


def command_pilot_check(recipe: dict, pilot: list[str]) -> list[dict]:
    """Each pilot block against the v2 window cuts that meet it, and its outer 72 cells on every side against
    clean_rows over the v1 VRT, where the seeds come from the neighbouring blocks."""
    floor, seed, radius = speckle_settings(recipe)
    v1.authorise_reads()
    vrt = gdal.Open(v1.https(recipe["sprout"]["from"]))
    cell = recipe["grid"]["pixel_size_deg"]
    out = []
    for block in pilot:
        ds = gdal.Open(v1.https(v1.block_object(recipe, block, "tif", pilot=True)))
        west, _, _, north, _, _ = ds.GetGeoTransform()
        bc, br = round((west + 180) / cell), round((90 - north) / cell)
        w, h = ds.RasterXSize, ds.RasterYSize
        row = {"block": block, "windows": {}}
        for cut in sorted(WINDOWS.glob("*-v2.tif")):
            cds = gdal.Open(str(cut))
            cw, _, _, cn, _, _ = cds.GetGeoTransform()
            cc, cr = round((cw + 180) / cell), round((90 - cn) / cell)
            c0, c1 = max(bc, cc), min(bc + w, cc + cds.RasterXSize)
            r0, r1 = max(br, cr), min(br + h, cr + cds.RasterYSize)
            if c1 <= c0 or r1 <= r0:
                continue
            ours = ds.GetRasterBand(1).ReadAsArray(c0 - bc, r0 - br, c1 - c0, r1 - r0)
            theirs = cds.GetRasterBand(1).ReadAsArray(c0 - cc, r0 - cr, c1 - c0, r1 - r0)
            row["windows"][cut.name.removesuffix("-v2.tif")] = {"cells": int(ours.size), "differ": int((ours != theirs).sum())}
        edges = {"north": (0, 0, w, radius), "south": (0, h - radius, w, radius),
                 "west": (0, 0, radius, h), "east": (w - radius, 0, radius, h)}
        cells = differ = 0
        for c, r, cols, rows in edges.values():
            for r_part in range(r, r + rows, 4096):
                n = min(4096, r + rows - r_part)
                ours = ds.GetRasterBand(1).ReadAsArray(c, r_part, cols, n)
                src = ds.GetRasterBand(2).ReadAsArray(c, r_part, cols, n)
                want = clean_rows(vrt, bc + c, br + r_part, cols, n, floor, seed, radius)
                cells += ours.size
                differ += int((ours != want["share"]).sum()) + int((src != want["source"]).sum())
        row["edge_cells"], row["edge_differ"] = cells, differ
        out.append(row)
    return out


def command_submit(recipe_path: Path, pilot: list[str] | None, approved: bool) -> None:
    recipe = v1.load_recipe(recipe_path)
    plan = make_plan(recipe, pilot)
    WORK.mkdir(parents=True, exist_ok=True)
    prefix = v1.scratch(recipe)
    name = v1.job_name(recipe, bool(pilot))
    config = v1.batch_job(prefix, len(plan["groups"]), "sprout/buildings_v2.py", CODE_FILES, PARALLEL, SHAPE)
    (WORK / "recipe.json").write_text(json.dumps(recipe, default=str) + "\n")
    (WORK / "plan.json").write_text(json.dumps(plan) + "\n")
    config_path = WORK / f"{name}.json"
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    sizes = [len(g) for g in plan["groups"]]
    print(f"job {name}: {len(sizes)} task(s), {sum(sizes)} blocks, {min(sizes)}–{max(sizes)} a task, "
          f"spot {SHAPE['machine']}, {min(len(sizes), PARALLEL)} at a time")
    print(f"config {config_path}")
    print(f"status: gcloud batch jobs describe {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"tasks:  gcloud batch tasks list --job={name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"cancel: gcloud batch jobs delete {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"output: {gcs.gs_join(prefix, 'pilot/') if pilot else gcs.gs_join(recipe['sprout']['path'], 'blocks/')}")
    if not approved:
        print("not submitted: pass --approved once the cost is approved")
        return
    for relative in CODE_FILES:
        gcs.upload_with_gcloud(ROOT / relative, prefix + "code/" + relative)
    for path in (WORK / "recipe.json", WORK / "plan.json"):
        gcs.upload_with_gcloud(path, prefix + "code/" + path.name)
    gcs.gcloud(["batch", "jobs", "submit", name, f"--location={gcs.REGION}", f"--config={config_path}"])
    print(f"submitted {name}", flush=True)


def totals(records) -> dict:
    records = list(records)
    out = {"blocks": len(records), "with_data": sum(1 for r in records if r.get("bytes"))}
    keys = ("bytes", "v1_bytes", "google_cells", "tempo_cells", "google_built_v1", "google_built", "tempo_built",
            "google_floor_zeroed", "google_seed_zeroed", "google_share_sum_v1", "google_share_sum", "tempo_share_sum",
            "tempo_changed", "seconds")
    for key in keys:
        out[key] = round(sum(r.get(key, 0) for r in records), 3)
    out["seconds_max"] = max((r.get("seconds", 0) for r in records), default=0)
    out["peak_memory_bytes_max"] = max((r.get("peak_memory_bytes", 0) for r in records), default=0)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("plan", "window", "pilotcheck", "submit", "run", "records", "collect", "check"))
    parser.add_argument("names", nargs="*", help="window names, for window")
    parser.add_argument("--recipe", type=Path, default=DEFAULT_RECIPE)
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--work", type=Path, default=Path("/tmp/work"))
    parser.add_argument("--pilot", nargs="?", const="W010N10,E020N00,E000N20", help="blocks, comma separated")
    parser.add_argument("--approved", action="store_true")
    args = parser.parse_args()
    recipe = v1.load_recipe(args.recipe)
    pilot = args.pilot.split(",") if args.pilot else None
    if args.command == "plan":
        command_plan(recipe)
    elif args.command == "window":
        for name in args.names:
            print(json.dumps(command_window(recipe, name)), flush=True)
    elif args.command == "pilotcheck":
        for row in command_pilot_check(recipe, pilot or ["W010N10", "E020N00", "E000N20"]):
            print(json.dumps(row), flush=True)
    elif args.command == "submit":
        command_submit(args.recipe, pilot, args.approved)
    elif args.command == "run":
        run_task(recipe, json.loads(args.plan.read_text()), args.work)
    elif args.command == "records":
        prefix = gcs.gs_join(v1.scratch(recipe), "pilot/") if pilot else gcs.gs_join(recipe["sprout"]["path"], "blocks/")
        records = v1.fetch_records(prefix, WORK / ("pilot-records" if pilot else "records"))
        for record in records.values():
            print(json.dumps(record))
        print(json.dumps(totals(records.values())))
    elif args.command == "collect":
        plan = make_plan(recipe, None)
        v1.command_collect(recipe, [b for g in plan["groups"] for b in g], WORK / "collect")
    elif args.command == "check":
        v1.command_check(recipe, pilot)


if __name__ == "__main__":
    main()
