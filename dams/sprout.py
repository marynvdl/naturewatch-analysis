#!/usr/bin/env python3
"""The dams sprout, version 4 (Stats Ledger task 07): version 3's `kind`, with a `since` band from the dam records.

The recipe is cookbook/recipes/dams-2026-10-v4.yaml. A block copies v3's `kind` cell for cell and burns the record
shapes of its own and its neighbouring record blocks with v3's rule: polygons and points mark the cells whose centre
they hold, lines every cell they touch. Each shape carries its dam's `since` from index.parquet. A cell keeps the
earliest dated year of the shapes marking it, as year - 1900 (1 for 1901 or before), and 0 where none is dated or v3's
`kind` is 0. Only the dominant pressure reads v4.

  python dams/sprout.py window kruger-south ...   from data/pressure-sample/: the window's v3 cut and record blocks

  python dams/sprout.py submit [--approved]       every v3 block on Batch, into the sprout path
  python dams/sprout.py records                    totals of the block records
  python dams/sprout.py collect                    the two-band VRT, once every block has a record
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import yaml
from osgeo import gdal, osr

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

gdal.UseExceptions()

RECIPE = yaml.safe_load((ROOT / "cookbook" / "recipes" / "dams-2026-10-v4.yaml").read_text())
PIXEL = float(RECIPE["grid"]["pixel_size_deg"])
ORIGIN_X, ORIGIN_Y = RECIPE["grid"]["origin"]
SINCE = RECIPE["sprout"]["bands"]["since"]
OFFSET, FLOOR = int(SINCE["offset"]), int(SINCE["floor"])
SAMPLE = ROOT / "data" / "pressure-sample"
COG_OPTIONS = ["COMPRESS=DEFLATE", "LEVEL=6", "BLOCKSIZE=512", "OVERVIEWS=NONE", "BIGTIFF=IF_SAFER", "NUM_THREADS=ALL_CPUS"]


# ---- pure helpers -------------------------------------------------------------------


def since_code(year) -> int:
    """A dam's year as the band stores it: year - 1900, at least 1; 0 when undated."""
    if year is None or (isinstance(year, float) and math.isnan(year)):
        return 0
    return int(max(FLOOR, min(255, int(year) - OFFSET)))


def earliest(*codes: np.ndarray) -> np.ndarray:
    """Cell by cell, the smallest code that is not 0, else 0."""
    big = np.full(codes[0].shape, 256, np.int32)
    for code in codes:
        big = np.where((code > 0) & (code < big), code, big)
    return np.where(big == 256, 0, big).astype(np.uint8)


def since_band(kind: np.ndarray, *burned: np.ndarray) -> np.ndarray:
    return np.where(kind == 0, 0, earliest(*burned)).astype(np.uint8)


def record_block(west: int, south: int) -> str:
    """The record blocks are named by their south-west corner: E030S30 is 30S_030E (30 to 20 S, 30 to 40 E)."""
    return f"{abs(south):02d}{'N' if south >= 0 else 'S'}_{abs(west):03d}{'E' if west >= 0 else 'W'}"


def record_blocks_near(bounds) -> list[str]:
    """The record blocks that meet the bounds, with one block more on every side."""
    west, south, east, north = bounds
    out = []
    for s in range(int(math.floor(south / 10)) * 10 - 10, int(math.ceil(north / 10)) * 10 + 10, 10):
        for w in range(int(math.floor(west / 10)) * 10 - 10, int(math.ceil(east / 10)) * 10 + 10, 10):
            if -90 <= s < 90:
                out.append(record_block(((w + 180) % 360) - 180, s))
    return out


# ---- burning ------------------------------------------------------------------------


def shapes_sql(shapes: list[str], index: str, bounds) -> str:
    """Dated shapes meeting the bounds: (value, geometry, lines), the earliest year burned last."""
    west, south, east, north = bounds
    pad = PIXEL
    files = ", ".join(f"'{p}'" for p in shapes)
    return f"""
        SELECT greatest({FLOOR}, least(255, i.since - {OFFSET}))::INTEGER AS value, s.geometry,
               ST_GeometryType(s.geometry)::VARCHAR LIKE '%LINESTRING' AS line
        FROM read_parquet([{files}]) s JOIN read_parquet('{index}') i USING (dam_id)
        WHERE i.since IS NOT NULL AND s.role IN ('reservoir', 'wall', 'point')
          AND ST_Intersects(s.geometry, ST_MakeEnvelope({west - pad}, {south - pad}, {east + pad}, {north + pad}))
        ORDER BY value DESC"""


def grid_dataset(bounds):
    west, south, east, north = bounds
    cols, rows = round((east - west) / PIXEL), round((north - south) / PIXEL)
    target = gdal.GetDriverByName("MEM").Create("", cols, rows, 1, gdal.GDT_Byte)
    target.SetGeoTransform((west, PIXEL, 0, north, 0, -PIXEL))
    target.SetProjection("EPSG:4326")
    target.GetRasterBand(1).Fill(0)
    return target


def burn_since(con, shapes: list[str], index: str, bounds, work: Path) -> tuple:
    """The areas and points (cell centre) and the lines (all touched), each burned with the earliest code into a MEM
    dataset over the bounds. Later burns win, and the rows come latest year first, so each cell keeps its earliest."""
    work.mkdir(parents=True, exist_ok=True)
    out, count = [], 0
    for lines in (False, True):
        dest = work / f"since-{'lines' if lines else 'areas'}.fgb"
        dest.unlink(missing_ok=True)
        geometry = "geometry" if lines else (
            f"CASE WHEN ST_GeometryType(geometry)::VARCHAR LIKE '%POINT' "
            f"THEN ST_Envelope(ST_Buffer(ST_PointOnSurface(geometry), {PIXEL / 2})) ELSE geometry END")
        sql = f"SELECT value, {geometry} AS geometry FROM ({shapes_sql(shapes, index, bounds)}) WHERE line = {lines} ORDER BY value DESC"
        n = con.execute(f"SELECT count(*) FROM ({sql})").fetchone()[0] if shapes else 0
        target = grid_dataset(bounds)
        if n:
            con.execute(f"COPY ({sql}) TO '{dest}' (FORMAT GDAL, DRIVER 'FlatGeobuf', LAYER_CREATION_OPTIONS 'SPATIAL_INDEX=NO')")
            vector = gdal.OpenEx(str(dest), gdal.OF_VECTOR)
            gdal.Rasterize(target, vector, options=gdal.RasterizeOptions(
                layers=[vector.GetLayer(0).GetName()], attribute="value", allTouched=lines))
            vector = None
            dest.unlink(missing_ok=True)
        count += int(n)
        out.append(target)
    return out[0], out[1], count


STRIP = 4096  # rows: a multiple of the 512-row tiles


def build(con, kind_band, shapes: list[str], index: str, bounds, work: Path, dest: Path) -> dict:
    """v4 over the bounds from v3's `kind` band (a GDAL band over the same bounds), strip by strip."""
    started = time.perf_counter()
    areas, lines, count = burn_since(con, shapes, index, bounds, work)
    cols, rows = areas.RasterXSize, areas.RasterYSize
    raw = work / f"{dest.stem}.raw.tif"
    out = gdal.GetDriverByName("GTiff").Create(str(raw), cols, rows, 2, gdal.GDT_Byte,
                                               ["TILED=YES", "BLOCKXSIZE=512", "BLOCKYSIZE=512", "COMPRESS=DEFLATE", "ZLEVEL=1", "BIGTIFF=IF_SAFER"])
    out.SetGeoTransform(areas.GetGeoTransform())
    out.SetProjection(areas.GetProjection())
    totals = {"kind_cells": 0, "dated_cells": 0, "dated_after_2015": 0, "burned_outside_kind": 0}
    for top in range(0, rows, STRIP):
        n = min(STRIP, rows - top)
        kind = kind_band.ReadAsArray(0, top, cols, n)
        a = areas.GetRasterBand(1).ReadAsArray(0, top, cols, n)
        b = lines.GetRasterBand(1).ReadAsArray(0, top, cols, n)
        since = since_band(kind, a, b)
        out.GetRasterBand(1).WriteArray(kind, 0, top)
        out.GetRasterBand(2).WriteArray(since, 0, top)
        marked = kind != 0
        totals["kind_cells"] += int(marked.sum())
        totals["dated_cells"] += int((since > 0).sum())
        totals["dated_after_2015"] += int((since > 115).sum())
        totals["burned_outside_kind"] += int(((a > 0) | (b > 0))[~marked].sum())
    areas = lines = None
    for index_, name in enumerate(("kind", "since"), start=1):
        band = out.GetRasterBand(index_)
        band.SetDescription(name)
        band.SetMetadataItem("values", json.dumps({str(k): v for k, v in RECIPE["sprout"]["bands"][name].items()}))
    out.SetMetadataItem("version", RECIPE["sprout"]["id"])
    out = None
    dest.parent.mkdir(parents=True, exist_ok=True)
    gdal.Translate(str(dest), str(raw), format="COG", creationOptions=COG_OPTIONS)
    raw.unlink()
    return {"dated_shapes": count, **totals, "bytes": dest.stat().st_size, "seconds": round(time.perf_counter() - started, 1)}


def connect():
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    return con


# ---- Batch --------------------------------------------------------------------------

RECORDS = "gs://nature-watch-bucket/seeds/dams/records/2026-10/v2/"
WORK = ROOT / "data" / "dams" / "sprout-v4"
TASKS = 8
PARALLEL = 8  # one external address a machine, and europe-west1 allows 8
CODE_FILES = ("dams/sprout.py", "cookbook/recipes/dams-2026-10-v4.yaml", "sprout/buildings.py", "sprout/cropland.py")


def _batch():
    sys.path.insert(0, str(ROOT / "sprout"))
    import buildings  # noqa: E402  sprout/buildings.py: groups, bootstrap, batch_job, records

    return buildings, buildings.gcs


def block_bounds(name: str) -> tuple[int, int, int, int]:
    """A v3 block (named as the records, by its south-west corner) as west, south, east, north."""
    lat, lon = name.split("_")
    south = int(lat[:-1]) * (1 if lat[-1] == "N" else -1)
    west = int(lon[:-1]) * (1 if lon[-1] == "E" else -1)
    return west, south, west + 10, south + 10


def block_object(block: str, suffix: str) -> str:
    return f"{RECIPE['sprout']['path']}blocks/{block}.{suffix}"


def run_task(plan: dict, work: Path) -> None:
    batch, gcs = _batch()
    if os.environ.get(gcs.BATCH_ENV) != "1":
        raise SystemExit("This runs as a Batch task in europe-west1. From this computer: python dams/sprout.py submit ...")
    work.mkdir(parents=True, exist_ok=True)
    con = connect()
    index = work / "index.parquet"
    gcs.vsi_copy(gcs.gs_to_vsi(RECORDS + "index.parquet"), str(index))
    shapes_cache: dict[str, str | None] = {}

    def shapes_of(name: str) -> str | None:
        if name not in shapes_cache:
            source = gcs.gs_to_vsi(f"{RECORDS}blocks/{name}/shapes.parquet")
            local = work / "shapes" / f"{name}.parquet"
            if gdal.VSIStatL(source) is None:
                shapes_cache[name] = None
            else:
                local.parent.mkdir(parents=True, exist_ok=True)
                gcs.vsi_copy(source, str(local))
                shapes_cache[name] = str(local)
        return shapes_cache[name]

    for block in plan["groups"][int(os.environ.get("BATCH_TASK_INDEX", "0"))]:
        data, record_path = block_object(block, "tif"), block_object(block, "json")
        if batch.is_complete(batch.read_record(record_path), data):
            print(f"skip {block}: already written", flush=True)
            continue
        bounds = block_bounds(block)
        shapes = [path for name in record_blocks_near(bounds) if (path := shapes_of(name))]
        v3 = gdal.Open(gcs.gs_to_vsi(f"{RECIPE['sprout']['from'].rsplit('/', 1)[0]}/blocks/{block}.tif"))
        local = work / f"{block}.tif"
        result = build(con, v3.GetRasterBand(1), shapes, str(index), bounds, work, local)
        transform, width, height = v3.GetGeoTransform(), v3.RasterXSize, v3.RasterYSize
        v3 = None
        for attempt in range(1, 5):
            try:
                batch.upload(local, data)
                break
            except (OSError, RuntimeError) as error:
                if attempt == 4:
                    raise
                print(f"upload {data} failed ({error}); retry {attempt}", flush=True)
                time.sleep(5 * attempt)
        local.unlink()
        record = {"block": block, **result, "width": width, "height": height, "transform": list(transform),
                  "peak_memory_bytes": batch.peak_memory_bytes(),
                  "written": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        gcs.vsi_write_text(gcs.gs_to_vsi(record_path), json.dumps(record, indent=1) + "\n")
        print(json.dumps(record), flush=True)


def v3_blocks() -> list[str]:
    _batch_, gcs = _batch()
    prefix = RECIPE["sprout"]["from"].rsplit("/", 1)[0] + "/blocks/"
    listing = subprocess.run(["gcloud", "storage", "ls", prefix + "*.tif", f"--project={gcs.PROJECT}"],
                             check=True, text=True, capture_output=True).stdout.split()
    return sorted(Path(path).stem for path in listing)


def command_submit(approved: bool) -> None:
    batch, gcs = _batch()
    blocks = v3_blocks()
    plan = {"groups": batch.groups(blocks, {b: 1.0 for b in blocks}, TASKS)}
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
    name = f"sprout-{RECIPE['sprout']['id']}-{stamp}"
    prefix = f"gs://nature-watch-bucket/scratch/sprout/{RECIPE['sprout']['id']}/jobs/{name}/"
    config = batch.batch_job(prefix, len(plan["groups"]), "dams/sprout.py", CODE_FILES, PARALLEL,
                             {**batch.SHAPE, "machine": "n2-standard-2", "disk_gb": 30})
    install = ("apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-pip\n"
               "python3 -m pip install -q --break-system-packages duckdb==2.0.0 pyyaml\n")
    command = "python3 /tmp/in/dams/sprout.py run --plan /tmp/in/plan.json --work /tmp/work\n"
    container = config["taskGroups"][0]["taskSpec"]["runnables"][0]["container"]
    container["commands"] = ["-c", "set -eu\n" + batch.bootstrap(prefix, CODE_FILES) + install + command]
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "plan.json").write_text(json.dumps(plan) + "\n")
    (WORK / "recipe.json").write_text(json.dumps(RECIPE, default=str) + "\n")
    config_path = WORK / f"{name}.json"
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    print(f"job {name}: {len(plan['groups'])} tasks, {len(blocks)} blocks, spot n2-standard-2, {PARALLEL} at a time")
    print(f"status: gcloud batch jobs describe {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"cancel: gcloud batch jobs delete {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"output: {RECIPE['sprout']['path']}blocks/")
    if not approved:
        print("not submitted: pass --approved once the cost is approved")
        return
    for relative in CODE_FILES:
        gcs.upload_with_gcloud(ROOT / relative, prefix + "code/" + relative)
    for path in (WORK / "recipe.json", WORK / "plan.json"):
        gcs.upload_with_gcloud(path, prefix + "code/" + path.name)
    gcs.gcloud(["batch", "jobs", "submit", name, f"--location={gcs.REGION}", f"--config={config_path}"])
    print(f"submitted {name}", flush=True)


def fetch_records() -> dict[str, dict]:
    batch, _gcs = _batch()
    return batch.fetch_records(RECIPE["sprout"]["path"] + "blocks/", WORK / "records")


def command_records() -> dict:
    records = fetch_records()
    keys = ("dated_shapes", "kind_cells", "dated_cells", "dated_after_2015", "burned_outside_kind", "bytes", "seconds")
    out = {"blocks": len(records), **{k: sum(r.get(k, 0) for r in records.values()) for k in keys},
           "seconds_max": max((r["seconds"] for r in records.values()), default=0),
           "peak_memory_bytes_max": max((r["peak_memory_bytes"] for r in records.values()), default=0)}
    print(json.dumps(out, indent=1))
    return out


def vrt_text(records: list[dict]) -> str:
    """Two bands over the global grid. A block without a COG reads 0."""
    width, height = round(360 / PIXEL), round(180 / PIXEL)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    lines = [f'<VRTDataset rasterXSize="{width}" rasterYSize="{height}">',
             f'  <SRS dataAxisToSRSAxisMapping="2,1">{srs.ExportToWkt()}</SRS>',
             f"  <GeoTransform>{ORIGIN_X}, {PIXEL}, 0, {ORIGIN_Y}, 0, {-PIXEL}</GeoTransform>",
             f'  <Metadata>\n    <MDI key="version">{RECIPE["sprout"]["id"]}</MDI>\n  </Metadata>']
    for index, name in enumerate(("kind", "since"), start=1):
        values = json.dumps({str(k): v for k, v in RECIPE["sprout"]["bands"][name].items()}).replace('"', "&quot;")
        lines += [f'  <VRTRasterBand dataType="Byte" band="{index}">', f"    <Description>{name}</Description>",
                  f'    <Metadata><MDI key="values">{values}</MDI></Metadata>']
        for r in records:
            x = round((r["transform"][0] - ORIGIN_X) / PIXEL)
            y = round((ORIGIN_Y - r["transform"][3]) / PIXEL)
            lines += ["    <SimpleSource>",
                      f'      <SourceFilename relativeToVRT="1">blocks/{r["block"]}.tif</SourceFilename>',
                      f"      <SourceBand>{index}</SourceBand>",
                      f'      <SrcRect xOff="0" yOff="0" xSize="{r["width"]}" ySize="{r["height"]}"/>',
                      f'      <DstRect xOff="{x}" yOff="{y}" xSize="{r["width"]}" ySize="{r["height"]}"/>',
                      "    </SimpleSource>"]
        lines.append("  </VRTRasterBand>")
    lines.append("</VRTDataset>")
    return "\n".join(lines) + "\n"


def command_collect() -> None:
    _batch_, gcs = _batch()
    blocks = v3_blocks()
    records = fetch_records()
    missing = sorted(set(blocks) - set(records))
    if missing:
        raise SystemExit(f"{len(missing)} blocks have no record, for example {missing[0]}")
    vrt = WORK / RECIPE["sprout"]["vrt"]
    vrt.write_text(vrt_text([records[b] for b in blocks]))
    gcs.upload_with_gcloud(vrt, RECIPE["sprout"]["path"] + vrt.name)
    print(f"{vrt.name}: {len(blocks)} blocks", flush=True)


# ---- laptop window -------------------------------------------------------------------


def command_window(name: str) -> dict:
    sys.path.insert(0, str(ROOT / "stats"))
    import ledger  # noqa: E402

    window = next(w for w in ledger.WINDOWS if w.name == name)
    v3 = ledger.DATA / name / "dams-2026-10-v3--v.tif"
    ds = gdal.Open(str(v3))
    kind = ds.GetRasterBand(1).ReadAsArray()
    records = SAMPLE / "dams"
    shapes = [str(p) for b in record_blocks_near(window.bounds) if (p := records / b / "shapes.parquet").exists()]
    dest = SAMPLE / name / "dams-2026-10-v4.tif"
    result = build(connect(), ds.GetRasterBand(1), shapes, str(records / "index.parquet"), window.bounds, SAMPLE / "work", dest)
    ds = gdal.Open(str(dest))
    check = ds.GetRasterBand(1).ReadAsArray()
    ds = None
    return {"window": name, "record_blocks": [Path(p).parent.name for p in shapes],
            "kind_equals_v3": bool((check == kind).all()), **result}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("window", "submit", "run", "records", "collect"))
    parser.add_argument("names", nargs="*")
    parser.add_argument("--approved", action="store_true")
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--work", type=Path, default=Path("/tmp/work"))
    parser.add_argument("--recipe", type=Path)  # passed by the shared job layout; the recipe is read from cookbook/
    args = parser.parse_args()
    if args.command == "window":
        for name in args.names:
            print(json.dumps(command_window(name)), flush=True)
    elif args.command == "submit":
        command_submit(args.approved)
    elif args.command == "run":
        run_task(json.loads(args.plan.read_text()), args.work)
    elif args.command == "records":
        command_records()
    else:
        command_collect()


if __name__ == "__main__":
    main()
