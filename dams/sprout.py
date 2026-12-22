#!/usr/bin/env python3
"""The dams sprout, version 4 (Stats Ledger task 07): version 3's `kind`, with a `since` band from the dam records.

The recipe is cookbook/recipes/dams-2026-10-v4.yaml. A block copies v3's `kind` cell for cell and burns the record
shapes of its own and its neighbouring record blocks with v3's rule: polygons and points mark the cells whose centre
they hold, lines every cell they touch. Each shape carries its dam's `since` from index.parquet. A cell keeps the
earliest dated year of the shapes marking it, as year - 1900 (1 for 1901 or before), and 0 where none is dated or v3's
`kind` is 0. Only the dominant pressure reads v4.

  python dams/sprout.py window kruger-south ...   from data/pressure-sample/: the window's v3 cut and record blocks

The Batch run is in sprout/pressure.py's job, which builds v4 blocks before the dominant pressure reads them.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import yaml
from osgeo import gdal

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


def burn_since(con, shapes: list[str], index: str, bounds, work: Path) -> tuple[np.ndarray, np.ndarray, int]:
    """The areas and points (cell centre) and the lines (all touched), each the earliest code. Later burns win, and
    the rows come latest year first, so each cell keeps its earliest."""
    work.mkdir(parents=True, exist_ok=True)
    out, count = [], 0
    for lines in (False, True):
        dest = work / f"since-{'lines' if lines else 'areas'}.fgb"
        dest.unlink(missing_ok=True)
        geometry = "geometry" if lines else (
            f"CASE WHEN ST_GeometryType(geometry)::VARCHAR LIKE '%POINT' "
            f"THEN ST_Envelope(ST_Buffer(ST_PointOnSurface(geometry), {PIXEL / 2})) ELSE geometry END")
        sql = f"SELECT value, {geometry} AS geometry FROM ({shapes_sql(shapes, index, bounds)}) WHERE line = {lines} ORDER BY value DESC"
        n = con.execute(f"SELECT count(*) FROM ({sql})").fetchone()[0]
        target = grid_dataset(bounds)
        if n:
            con.execute(f"COPY ({sql}) TO '{dest}' (FORMAT GDAL, DRIVER 'FlatGeobuf', LAYER_CREATION_OPTIONS 'SPATIAL_INDEX=NO')")
            vector = gdal.OpenEx(str(dest), gdal.OF_VECTOR)
            gdal.Rasterize(target, vector, options=gdal.RasterizeOptions(
                layers=[vector.GetLayer(0).GetName()], attribute="value", allTouched=lines))
            vector = None
            dest.unlink(missing_ok=True)
        count += int(n)
        out.append(target.GetRasterBand(1).ReadAsArray())
    return out[0], out[1], count


def write_v4(kind: np.ndarray, since: np.ndarray, bounds, dest: Path) -> int:
    mem = grid_dataset(bounds)
    mem.AddBand(gdal.GDT_Byte)
    for index, (name, values) in enumerate((("kind", kind), ("since", since)), start=1):
        band = mem.GetRasterBand(index)
        band.WriteArray(values)
        band.SetDescription(name)
        band.SetMetadataItem("values", json.dumps({str(k): v for k, v in RECIPE["sprout"]["bands"][name].items()}))
    mem.SetMetadataItem("version", RECIPE["sprout"]["id"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    gdal.Translate(str(dest), mem, format="COG", creationOptions=COG_OPTIONS)
    return dest.stat().st_size


def build(con, kind: np.ndarray, shapes: list[str], index: str, bounds, work: Path, dest: Path) -> dict:
    started = time.perf_counter()
    areas, lines, count = burn_since(con, shapes, index, bounds, work)
    since = since_band(kind, areas, lines)
    marked = kind != 0
    size = write_v4(kind, since, bounds, dest)
    years = np.bincount(since[marked], minlength=256)
    return {
        "dated_shapes": count,
        "kind_cells": int(marked.sum()),
        "dated_cells": int((marked & (since > 0)).sum()),
        "dated_after_2015": int(years[116:].sum()),
        "burned_outside_kind": int(((areas > 0) | (lines > 0))[~marked].sum()),
        "bytes": size,
        "seconds": round(time.perf_counter() - started, 1),
    }


def connect():
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    return con


# ---- laptop window -------------------------------------------------------------------


def command_window(name: str) -> dict:
    sys.path.insert(0, str(ROOT / "stats"))
    import ledger  # noqa: E402

    window = next(w for w in ledger.WINDOWS if w.name == name)
    v3 = ledger.DATA / name / "dams-2026-10-v3--v.tif"
    ds = gdal.Open(str(v3))
    kind = ds.GetRasterBand(1).ReadAsArray()
    ds = None
    records = SAMPLE / "dams"
    shapes = [str(p) for b in record_blocks_near(window.bounds) if (p := records / b / "shapes.parquet").exists()]
    dest = SAMPLE / name / "dams-2026-10-v4.tif"
    result = build(connect(), kind, shapes, str(records / "index.parquet"), window.bounds, SAMPLE / "work", dest)
    ds = gdal.Open(str(dest))
    check = ds.GetRasterBand(1).ReadAsArray()
    ds = None
    return {"window": name, "record_blocks": [Path(p).parent.name for p in shapes],
            "kind_equals_v3": bool((check == kind).all()), **result}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("window",))
    parser.add_argument("names", nargs="+")
    args = parser.parse_args()
    for name in args.names:
        print(json.dumps(command_window(name)), flush=True)


if __name__ == "__main__":
    main()
