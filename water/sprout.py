#!/usr/bin/env python3
"""Burn the water features onto the sprout grid: `dams` and `water-works`, one uint8 band each.

  python water/sprout.py features orange    data/water/features/{dams,water-works}-orange.parquet: the kept features
  python water/sprout.py window orange      data/water/sprout/{dams,water-works}/orange.tif

dams         `kind` 0 none, 1 reservoir, 2 dam.
water-works  `kind` 0 none, 1 canal, 2 weir, 3 pipeline, 4 wastewater.

Polygons mark the cells whose centre they hold, and points the cell they fall in. Lines mark every cell they touch,
as roads. Each pass burns in ascending value, and a cell keeps the highest value of the two passes. There is no nodata.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from osgeo import gdal

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "roads"))
sys.path.append(str(HERE))

import rules  # noqa: E402
import seed as roads_seed  # noqa: E402  roads/seed.py: connect, peak memory
import sprout as roads_sprout  # noqa: E402  roads/sprout.py: grid snapping, COG options

gdal.UseExceptions()

DATA = HERE.parent / "data" / "water"
PIXEL = rules.DAMS["grid"]["pixel_size_deg"]
ORIGIN = tuple(rules.DAMS["grid"]["origin"])
LAYERS = {
    "dams": {"recipe": rules.DAMS, "values": rules.DAM_VALUES, "columns": rules.DAM_COLUMNS},
    "water-works": {"recipe": rules.WORKS, "values": rules.WORK_VALUES, "columns": rules.WORK_COLUMNS},
}


def window_sources(name: str) -> dict[str, str]:
    files = {"infra": DATA / "infra" / f"{name}.parquet", "water": DATA / "basewater" / f"{name}.parquet",
             "gdw_dams": DATA / "gdw" / f"{name}-barriers.parquet", "gdw_reservoirs": DATA / "gdw" / f"{name}-reservoirs.parquet"}
    return {k: f"read_parquet('{v}')" for k, v in files.items()}


def query(layer: str, sources: dict[str, str]) -> str:
    if layer == "dams":
        return rules.dams_query(sources["infra"], sources["water"], sources["gdw_dams"], sources["gdw_reservoirs"])
    return rules.works_query(sources["infra"], sources["water"])


def write_features(con, layer: str, sources: dict[str, str], dest: Path) -> list:
    dest.parent.mkdir(parents=True, exist_ok=True)
    values = LAYERS[layer]["values"]
    con.execute(
        f"COPY (SELECT *, {rules.value_sql(values)} AS value FROM ({query(layer, sources)}) ORDER BY value) "
        f"TO '{dest}' (FORMAT parquet, COMPRESSION zstd)"
    )
    extra = ", source" if layer == "dams" else ""
    return con.execute(
        f"SELECT kind{extra}, ST_GeometryType(geometry)::VARCHAR, count(*), "
        f"round(sum(CASE WHEN ST_GeometryType(geometry)::VARCHAR LIKE '%POLYGON' THEN ST_Area_Spheroid(geometry) END) / 1e6, 2), "
        f"round(sum(CASE WHEN ST_GeometryType(geometry)::VARCHAR LIKE '%LINESTRING' THEN ST_Length_Spheroid(geometry) END) / 1e3, 1) "
        f"FROM read_parquet('{dest}') GROUP BY ALL ORDER BY ALL"
    ).fetchall()


def burn_file(con, features: Path, lines: bool, dest: Path) -> int:
    """A FlatGeobuf of (value, geometry) in ascending value: the lines, or the polygons with points as one-cell squares."""
    kind = "ST_GeometryType(geometry)::VARCHAR"
    where = f"{kind} LIKE '%LINESTRING'" if lines else f"{kind} NOT LIKE '%LINESTRING'"
    geometry = "geometry" if lines else (
        f"CASE WHEN {kind} LIKE '%POINT' THEN ST_Envelope(ST_Buffer(ST_PointOnSurface(geometry), {PIXEL / 2})) ELSE geometry END"
    )
    dest.unlink(missing_ok=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    count = con.execute(f"SELECT count(*) FROM read_parquet('{features}') WHERE {where}").fetchone()[0]
    if not count:
        return 0
    con.execute(
        f"COPY (SELECT value, {geometry} AS geometry FROM read_parquet('{features}') WHERE {where} ORDER BY value) "
        f"TO '{dest}' (FORMAT GDAL, DRIVER 'FlatGeobuf', LAYER_CREATION_OPTIONS 'SPATIAL_INDEX=NO')"
    )
    return int(count)


def grid_dataset(bounds):
    west, north, cols, rows = roads_sprout.snapped(bounds, PIXEL, ORIGIN)
    target = gdal.GetDriverByName("MEM").Create("", cols, rows, 1, gdal.GDT_Byte)
    target.SetGeoTransform((west, PIXEL, 0, north, 0, -PIXEL))
    target.SetProjection("EPSG:4326")
    target.GetRasterBand(1).Fill(0)
    return target


def burn(source: Path, bounds, all_touched: bool) -> np.ndarray:
    target = grid_dataset(bounds)
    if source.exists():
        vector = gdal.OpenEx(str(source), gdal.OF_VECTOR)
        gdal.Rasterize(target, vector, options=gdal.RasterizeOptions(
            layers=[vector.GetLayer(0).GetName()], attribute="value", allTouched=all_touched))
        vector = None
    return target.GetRasterBand(1).ReadAsArray()


def write_cog(values: np.ndarray, bounds, layer: str, dest: Path) -> int:
    mem = grid_dataset(bounds)
    band = mem.GetRasterBand(1)
    band.WriteArray(values)
    recipe = LAYERS[layer]["recipe"]
    band.SetDescription("kind")
    band.SetMetadataItem("values", json.dumps({str(k): v for k, v in recipe["sprout"]["bands"]["kind"].items()}))
    mem.SetMetadataItem("version", recipe["sprout"]["id"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    gdal.Translate(str(dest), mem, format="COG", creationOptions=roads_sprout.COG_OPTIONS)
    return dest.stat().st_size


def features_path(layer: str, name: str) -> Path:
    return DATA / "features" / f"{layer}-{name}.parquet"


def command_features(name: str) -> None:
    con = roads_seed.connect()
    for layer in LAYERS:
        rows = write_features(con, layer, window_sources(name), features_path(layer, name))
        print(layer, name)
        for row in rows:
            print("  ", row)


def command_window(name: str, bounds) -> list[dict]:
    con = roads_seed.connect()
    records = []
    for layer in LAYERS:
        started = time.perf_counter()
        features = features_path(layer, name)
        work = DATA / "work"
        areas = burn_file(con, features, False, work / f"{layer}-{name}-areas.fgb")
        lines = burn_file(con, features, True, work / f"{layer}-{name}-lines.fgb")
        values = np.maximum(burn(work / f"{layer}-{name}-areas.fgb", bounds, False),
                            burn(work / f"{layer}-{name}-lines.fgb", bounds, True))
        dest = DATA / "sprout" / layer / f"{name}.tif"
        stored = write_cog(values, bounds, layer, dest)
        counts = np.bincount(values.ravel(), minlength=256)
        names = {v: k for k, v in LAYERS[layer]["values"].items()}
        record = {
            "layer": layer, "window": name, "area_features": areas, "line_features": lines, "bytes": stored,
            "cells": int(values.size), "marked_cells": int(counts[1:].sum()),
            "by_value": {names.get(v, str(v)): int(counts[v]) for v in range(1, 256) if counts[v]},
            "wall_seconds": round(time.perf_counter() - started, 1), "peak_memory_bytes": roads_seed.peak_memory_bytes(),
        }
        print(json.dumps(record))
        records.append(record)
    return records


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("features", "window"))
    parser.add_argument("name")
    args = parser.parse_args()
    import yaml

    boxes = {b["name"]: b for b in yaml.safe_load((HERE / "boxes.yaml").read_text())["boxes"]}
    if args.command == "features":
        command_features(args.name)
    else:
        command_window(args.name, tuple(boxes[args.name]["bounds"]))


if __name__ == "__main__":
    main()
