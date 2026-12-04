#!/usr/bin/env python3
"""Burn the railways seed onto the sprout grid: one uint8 band, `status`.

  python railways/sprout.py window gauteng      data/railways/sprout/gauteng.tif

`status` 0 none, 1 abandoned, 2 disused, 3 working (rules.py). Each kept segment is cut into pieces by its flags
(rules.pieces): tunnel parts are left out, and each piece takes its own status. A cell is a rail cell when a piece
touches it (all-touched, as roads). The highest status wins: pieces are burned in ascending status.
There is no nodata.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr, osr

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "roads"))
sys.path.append(str(HERE))

import rules  # noqa: E402
import seed as roads_seed  # noqa: E402  roads/seed.py: connect, peak memory
import sprout as roads_sprout  # noqa: E402  roads/sprout.py: grid snapping, COG options

gdal.UseExceptions()
ogr.UseExceptions()

DATA = HERE.parent / "data" / "railways"
PIXEL = rules.RECIPE["grid"]["pixel_size_deg"]
ORIGIN = tuple(rules.RECIPE["grid"]["origin"])
RELEASE = str(rules.RECIPE["source"]["release"])
SPROUT_ID = rules.RECIPE["sprout"]["id"]
VALUES = {int(k): v for k, v in rules.RECIPE["sprout"]["bands"]["status"].items()}


def piece_geometries(rows):
    """(status, shapely line) for every burned piece of (class, rail_flags, wkb) rows, in ascending status."""
    import shapely
    from shapely.ops import substring

    out = []
    for cls, rail_flags, wkb in rows:
        parts = rules.pieces(cls, rail_flags)
        if not parts:
            continue
        line = shapely.from_wkb(bytes(wkb))
        for a, b, value in parts:
            piece = line if (a, b) == (0.0, 1.0) else substring(line, a, b, normalized=True)
            if not piece.is_empty:
                out.append((value, piece))
    out.sort(key=lambda item: item[0])
    return out


def grid_dataset(bounds):
    """A MEM byte band over bounds on the sprout grid, filled with 0."""
    west, north, cols, rows = roads_sprout.snapped(bounds, PIXEL, ORIGIN)
    target = gdal.GetDriverByName("MEM").Create("", cols, rows, 1, gdal.GDT_Byte)
    target.SetGeoTransform((west, PIXEL, 0, north, 0, -PIXEL))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    target.SetProjection(srs.ExportToWkt())
    target.GetRasterBand(1).Fill(0)
    return target


def burn(pieces, bounds):
    """The status band over bounds, as a MEM dataset."""
    target = grid_dataset(bounds)
    vector = gdal.GetDriverByName("MEM").Create("", 0, 0, 0, gdal.GDT_Unknown)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    layer = vector.CreateLayer("pieces", srs, ogr.wkbLineString)
    layer.CreateField(ogr.FieldDefn("value", ogr.OFTInteger))
    for value, piece in pieces:
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetField("value", int(value))
        feature.SetGeometry(ogr.CreateGeometryFromWkb(piece.wkb))
        layer.CreateFeature(feature)
    gdal.RasterizeLayer(target, [1], layer, options=["ATTRIBUTE=value", "ALL_TOUCHED=TRUE"])
    return target


def write_cog(mem, dest: Path) -> int:
    band = mem.GetRasterBand(1)
    band.SetDescription("status")
    band.SetMetadataItem("values", json.dumps({str(k): v for k, v in VALUES.items()}))
    mem.SetMetadataItem("version", SPROUT_ID)
    mem.SetMetadataItem("source_release", RELEASE)
    dest.parent.mkdir(parents=True, exist_ok=True)
    gdal.Translate(str(dest), mem, format="COG", creationOptions=roads_sprout.COG_OPTIONS)
    return dest.stat().st_size


def window(name: str) -> dict:
    import yaml

    bounds = tuple({b["name"]: b for b in yaml.safe_load((HERE / "boxes.yaml").read_text())["boxes"]}[name]["bounds"])
    started = time.perf_counter()
    con = roads_seed.connect()
    rows = con.execute(
        f"SELECT class, rail_flags, ST_AsWKB(geometry) FROM read_parquet('{DATA / 'seed' / (name + '.parquet')}')"
    ).fetchall()
    rows = [(c, [dict(f) for f in (fl or [])], w) for c, fl, w in rows]
    pieces = piece_geometries(rows)
    mem = burn(pieces, bounds)
    counts = np.bincount(mem.GetRasterBand(1).ReadAsArray().ravel(), minlength=256)
    dest = DATA / "sprout" / f"{name}.tif"
    stored = write_cog(mem, dest)
    record = {
        "window": name, "segments": len(rows), "pieces": len(pieces), "bytes": stored,
        "cells": {VALUES[v]: int(counts[v]) for v in VALUES if v and counts[v]},
        "wall_seconds": round(time.perf_counter() - started, 1), "peak_memory_bytes": roads_seed.peak_memory_bytes(),
    }
    print(json.dumps(record))
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("window",))
    parser.add_argument("name")
    args = parser.parse_args()
    window(args.name)


if __name__ == "__main__":
    main()
