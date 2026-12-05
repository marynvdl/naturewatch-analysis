#!/usr/bin/env python3
"""The Mines seed rows and sprout for a window.

  python mines/sprout.py features mpumalanga    data/mines/features/<name>.parquet: the kept footprints, one row each
  python mines/sprout.py window mpumalanga      data/mines/sprout/<name>.tif

The rules are in cookbook/recipes/mines-2026-10-v1.yaml (mines/rules.py): Tang and Werner, Xu et al. version 3, and
every OpenStreetMap quarry and landfill; a row's `since`, the year from which the map shows it; and the sprout's two
uint8 bands, `sources` (a bit per source covering the cell) and `since` (the earliest dated year, as year − 1900, 0
where none is dated). A polygon marks the cells whose centre it holds. There is no nodata.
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
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "roads"))
sys.path.append(str(HERE))

import rules  # noqa: E402
import seed as roads_seed  # noqa: E402  roads/seed.py: connect, peak memory
import sprout as roads_sprout  # noqa: E402  roads/sprout.py: grid snapping, COG options

gdal.UseExceptions()

DATA = ROOT / "data" / "mines"
PIXEL = 0.00025
ORIGIN = (-180.0, 90.0)
BITS = rules.BITS
COLUMNS = ("source", "source_id", "kind", "name", "operator", "resource", "since", "status", "area_km2")


def xu_dated(xu: str) -> str:
    """Xu polygons with their year table joined, as the rows the features query reads: Row, status, since, geometry."""
    return f"(SELECT Row, status, {rules.since_sql()} AS since, geometry FROM {xu})"


def features_query(tang: str, xu: str, landuse: str, xu_all: str | None = None) -> str:
    """The seed rows of a window or block. `tang` has OBJECTID and geometry; `xu` and `xu_all` have Row, status, since
    and geometry, `xu_all` every Xu polygon a footprint may meet (by default `xu`); `landuse` is an Overture read."""
    xu_all = xu_all or xu
    return f"""
        WITH xu AS (
            SELECT 'xu' AS source, Row::VARCHAR AS source_id, 'mine' AS kind, NULL::VARCHAR AS name,
                   NULL::VARCHAR AS operator, NULL::VARCHAR AS resource, since::INTEGER AS since,
                   status::INTEGER AS status, geometry FROM {xu}
        ),
        others AS (
            SELECT 'tang' AS source, OBJECTID::VARCHAR AS source_id, 'mine' AS kind, NULL::VARCHAR AS name,
                   NULL::VARCHAR AS operator, NULL::VARCHAR AS resource, geometry FROM {tang}
            UNION ALL
            SELECT 'osm', osm_id, osm_group, name, source_tags['operator'], source_tags['resource'], geometry
            FROM ({rules.osm_query(landuse)})
        ),
        dated AS (
            SELECT o.*, (SELECT min(x.since) FROM {xu_all} x WHERE ST_Intersects(o.geometry, x.geometry))::INTEGER AS since,
                   NULL::INTEGER AS status
            FROM others o
        )
        SELECT {', '.join(COLUMNS[:-1])}, round(ST_Area_Spheroid(geometry) / 1e6, 4) AS area_km2,
               {{'xmin': ST_XMin(geometry), 'ymin': ST_YMin(geometry), 'xmax': ST_XMax(geometry), 'ymax': ST_YMax(geometry)}} AS bbox,
               geometry
        FROM (SELECT * FROM xu UNION ALL BY NAME SELECT * FROM dated)
    """


def command_features(name: str) -> list:
    con = roads_seed.connect()
    windows = DATA / "windows"
    tang = f"read_parquet('{windows / f'tang-{name}.parquet'}')"
    xu = xu_dated(f"read_parquet('{windows / f'xu-{name}.parquet'}')")
    landuse = f"read_parquet('{DATA / 'landuse' / f'{name}.parquet'}')"
    dest = DATA / "features" / f"{name}.parquet"
    dest.parent.mkdir(parents=True, exist_ok=True)
    con.execute(f"COPY ({features_query(tang, xu, landuse)} ORDER BY source, kind, source_id) "
                f"TO '{dest}' (FORMAT parquet, COMPRESSION zstd)")
    return con.execute(
        f"SELECT source, kind, count(*), count(since), min(since), round(sum(area_km2), 1) FROM read_parquet('{dest}') "
        f"GROUP BY ALL ORDER BY ALL"
    ).fetchall()


def grid_dataset(bounds):
    west, north, cols, rows = roads_sprout.snapped(bounds, PIXEL, ORIGIN)
    target = gdal.GetDriverByName("MEM").Create("", cols, rows, 1, gdal.GDT_Byte)
    target.SetGeoTransform((west, PIXEL, 0, north, 0, -PIXEL))
    target.SetProjection("EPSG:4326")
    target.GetRasterBand(1).Fill(0)
    return target


def burn(con, query: str, bounds, value_sql: str, work: Path) -> np.ndarray | None:
    """Rasterize `query`'s rows with `value_sql` as the value, in the query's order, so the last row written wins.
    None when the query has no row."""
    src = work / "burn.fgb"
    src.unlink(missing_ok=True)
    if not con.execute(f"SELECT count(*) FROM ({query})").fetchone()[0]:
        return None
    con.execute(f"COPY (SELECT {value_sql} AS value, geometry FROM ({query})) TO '{src}' "
                f"(FORMAT GDAL, DRIVER 'FlatGeobuf', LAYER_CREATION_OPTIONS 'SPATIAL_INDEX=NO')")
    target = grid_dataset(bounds)
    vector = gdal.OpenEx(str(src), gdal.OF_VECTOR)
    gdal.Rasterize(target, vector, options=gdal.RasterizeOptions(
        layers=[vector.GetLayer(0).GetName()], attribute="value", allTouched=False))
    vector = None
    values = target.GetRasterBand(1).ReadAsArray()
    target = None
    src.unlink(missing_ok=True)
    return values


def burn_features(con, features: str, bounds, work: Path) -> tuple[np.ndarray, np.ndarray]:
    """The `sources` and `since` bands. A 10° block is 40,000 × 40,000 cells, so each pass is combined in place."""
    _, _, cols, rows = roads_sprout.snapped(bounds, PIXEL, ORIGIN)
    sources = np.zeros((rows, cols), dtype=np.uint8)
    for (source, kind), bit in BITS.items():
        where = f"source = '{source}'" + (f" AND kind = '{kind}'" if kind else "")
        mask = burn(con, f"SELECT geometry FROM {features} WHERE {where}", bounds, "1", work)
        if mask is not None:
            np.multiply(mask, bit, out=mask)
            np.bitwise_or(sources, mask, out=sources)
            del mask
    # Latest first, so the earliest year is written last and wins.
    since = burn(con, f"SELECT since, geometry FROM {features} WHERE since IS NOT NULL ORDER BY since DESC",
                 bounds, f"since - {rules.SINCE_OFFSET}", work)
    if since is None:
        since = np.zeros((rows, cols), dtype=np.uint8)
    return sources, since


def write_cog(sources: np.ndarray, since: np.ndarray, bounds, dest: Path) -> int:
    west, north, cols, rows = roads_sprout.snapped(bounds, PIXEL, ORIGIN)
    mem = gdal.GetDriverByName("MEM").Create("", cols, rows, 2, gdal.GDT_Byte)
    mem.SetGeoTransform((west, PIXEL, 0, north, 0, -PIXEL))
    mem.SetProjection("EPSG:4326")
    for i, (band_name, values) in enumerate((("sources", sources), ("since", since)), 1):
        band = mem.GetRasterBand(i)
        band.WriteArray(values)
        band.SetDescription(band_name)
    mem.GetRasterBand(1).SetMetadataItem("bits", json.dumps({str(v): f"{s} {k or ''}".strip() for (s, k), v in BITS.items()}))
    mem.GetRasterBand(2).SetMetadataItem("values", "year - 1900; 0 none dated")
    dest.parent.mkdir(parents=True, exist_ok=True)
    gdal.Translate(str(dest), mem, format="COG", creationOptions=roads_sprout.COG_OPTIONS)
    return dest.stat().st_size


def command_window(name: str, bounds) -> dict:
    started = time.perf_counter()
    con = roads_seed.connect()
    work = DATA / "sprout"
    work.mkdir(parents=True, exist_ok=True)
    features = f"read_parquet('{DATA / 'features' / f'{name}.parquet'}')"
    sources, since = burn_features(con, features, bounds, work)
    dest = work / f"{name}.tif"
    size = write_cog(sources, since, bounds, dest)
    marked = sources > 0
    return {"box": name, "cog_bytes": size, "cells": int(marked.sum()), "dated_cells": int((since > 0).sum()),
            "sources_values": {int(v): int(c) for v, c in zip(*np.unique(sources[marked], return_counts=True))},
            "wall_seconds": round(time.perf_counter() - started, 1), "peak_memory_bytes": roads_seed.peak_memory_bytes()}


def main() -> None:
    import yaml

    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["features", "window"])
    p.add_argument("name")
    args = p.parse_args()
    boxes = {b["name"]: b for b in yaml.safe_load((HERE / "boxes.yaml").read_text())["boxes"]}
    if args.cmd == "features":
        for row in command_features(args.name):
            print(row)
    else:
        print(json.dumps(command_window(args.name, boxes[args.name]["bounds"]), indent=2))


if __name__ == "__main__":
    main()
