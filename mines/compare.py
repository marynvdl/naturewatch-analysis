#!/usr/bin/env python3
"""Compare the mine sources in each window, cell by cell on the sprout grid.

  python mines/compare.py window mpumalanga     data/mines/compare/<name>.json and <name>-layers.tif (one band per layer)

Each layer marks the cells whose centre a polygon holds, as the sprout will. A cell's area is taken at its latitude on the
WGS84 spheroid (the authalic radius), so km² are true areas, not degree counts.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
from osgeo import gdal

HERE = Path(__file__).parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "roads"))
sys.path.append(str(HERE))

import rules  # noqa: E402
import seed as roads_seed  # noqa: E402  roads/seed.py: connect
import sprout as roads_sprout  # noqa: E402  roads/sprout.py: grid snapping

gdal.UseExceptions()

DATA = ROOT / "data" / "mines"
PIXEL = 0.00025
ORIGIN = (-180.0, 90.0)
AUTHALIC_RADIUS_M = 6371007.181


def layer_queries(name: str) -> dict[str, str]:
    windows = DATA / "windows"
    landuse = f"read_parquet('{DATA / 'landuse' / f'{name}.parquet'}')"
    out = {s: f"SELECT geometry FROM read_parquet('{windows / f'{s}-{name}.parquet'}')" for s in ("maus", "tang", "xu")}
    for group in rules.OSM_GROUPS:
        out[f"osm_{group}"] = f"SELECT geometry FROM ({rules.osm_query(landuse)}) WHERE osm_group = '{group}'"
    return out


def grid(bounds):
    west, north, cols, rows = roads_sprout.snapped(bounds, PIXEL, ORIGIN)
    target = gdal.GetDriverByName("MEM").Create("", cols, rows, 1, gdal.GDT_Byte)
    target.SetGeoTransform((west, PIXEL, 0, north, 0, -PIXEL))
    target.SetProjection("EPSG:4326")
    return target, north, rows, cols


def cell_km2(north: float, rows: int) -> np.ndarray:
    """Area of one cell in each row, on the authalic sphere."""
    top = np.radians(north - PIXEL * np.arange(rows))
    bottom = top - math.radians(PIXEL)
    return AUTHALIC_RADIUS_M ** 2 * math.radians(PIXEL) * (np.sin(top) - np.sin(bottom)) / 1e6


def burn(con, query: str, bounds, work: Path) -> np.ndarray:
    src = work / "burn.fgb"
    src.unlink(missing_ok=True)
    count = con.execute(f"SELECT count(*) FROM ({query})").fetchone()[0]
    target, *_ = grid(bounds)
    target.GetRasterBand(1).Fill(0)
    if count:
        con.execute(f"COPY (SELECT 1 AS value, geometry FROM ({query})) TO '{src}' "
                    f"(FORMAT GDAL, DRIVER 'FlatGeobuf', LAYER_CREATION_OPTIONS 'SPATIAL_INDEX=NO')")
        vector = gdal.OpenEx(str(src), gdal.OF_VECTOR)
        gdal.Rasterize(target, vector, options=gdal.RasterizeOptions(
            layers=[vector.GetLayer(0).GetName()], attribute="value", allTouched=False))
        vector = None
    return target.GetRasterBand(1).ReadAsArray().astype(bool)


def command_window(name: str, bounds) -> dict:
    con = roads_seed.connect()
    work = DATA / "compare"
    work.mkdir(parents=True, exist_ok=True)
    queries = layer_queries(name)
    masks = {k: burn(con, q, bounds, work) for k, q in queries.items()}
    _, north, rows, cols = grid(bounds)
    km2 = cell_km2(north, rows)[:, None]

    def area(mask) -> float:
        return round(float((mask * km2).sum()), 2)

    keys = list(masks)
    sat = ("maus", "tang", "xu")
    any_sat = np.logical_or.reduce([masks[k] for k in sat])
    any_osm_mine = masks["osm_quarry"] | masks["osm_mine_waste"]
    result = {
        "box": name,
        "km2": {k: area(m) for k, m in masks.items()},
        "only": {k: area(m & ~np.logical_or.reduce([masks[o] for o in keys if o != k])) for k, m in masks.items()},
        "pairs": {f"{a}&{b}": area(masks[a] & masks[b]) for i, a in enumerate(keys) for b in keys[i + 1:]},
        "satellite_any": area(any_sat),
        "satellite_all_three": area(np.logical_and.reduce([masks[k] for k in sat])),
        "satellite_two_or_more": area(sum(masks[k].astype(np.uint8) for k in sat) >= 2),
        "osm_mine_any": area(any_osm_mine),
        "osm_mine_not_satellite": area(any_osm_mine & ~any_sat),
        "satellite_not_osm_mine": area(any_sat & ~any_osm_mine),
        "union_satellite_osm_mine": area(any_sat | any_osm_mine),
    }
    # Each layer as a band, for the imagery renders.
    stack = gdal.GetDriverByName("GTiff").Create(str(work / f"{name}-layers.tif"), cols, rows, len(keys), gdal.GDT_Byte,
                                                 options=["COMPRESS=DEFLATE"])
    stack.SetGeoTransform(grid(bounds)[0].GetGeoTransform())
    stack.SetProjection("EPSG:4326")
    for i, k in enumerate(keys, 1):
        band = stack.GetRasterBand(i)
        band.WriteArray(masks[k].astype(np.uint8))
        band.SetDescription(k)
    stack = None
    (work / f"{name}.json").write_text(json.dumps(result, indent=2))
    return result


def main() -> None:
    import yaml

    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["window"])
    p.add_argument("name")
    args = p.parse_args()
    boxes = {b["name"]: b for b in yaml.safe_load((HERE / "boxes.yaml").read_text())["boxes"]}
    print(json.dumps(command_window(args.name, boxes[args.name]["bounds"]), indent=2))


if __name__ == "__main__":
    main()
