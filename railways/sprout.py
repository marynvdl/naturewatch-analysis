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


def substring(points: np.ndarray, a: float, b: float) -> np.ndarray | None:
    """The part of a line from fraction a to b of its planar length, as Shapely's substring(normalized=True).

    In numpy, so the Batch container needs no Shapely. None when the part has no length.
    """
    steps = np.hypot(*np.diff(points, axis=0).T)
    cum = np.concatenate([[0.0], np.cumsum(steps)])
    total = cum[-1]
    if total == 0 or b <= a:
        return None
    if (a, b) == (0.0, 1.0):
        return points
    d0, d1 = a * total, b * total

    def at(d):
        i = min(int(np.searchsorted(cum, d, side="right")) - 1, len(steps) - 1)
        t = 0.0 if steps[i] == 0 else (d - cum[i]) / steps[i]
        return points[i] + t * (points[i + 1] - points[i])

    inside = points[(cum > d0) & (cum < d1)]
    return np.vstack([at(d0), inside, at(d1)])


def piece_geometries(rows):
    """(status, OGR line) for every burned piece of (class, rail_flags, wkb) rows, in ascending status."""
    out = []
    for cls, rail_flags, wkb in rows:
        parts = rules.pieces(cls, rail_flags)
        if not parts:
            continue
        geometry = ogr.CreateGeometryFromWkb(bytes(wkb))
        lines = [geometry] if geometry.GetGeometryType() in (ogr.wkbLineString, ogr.wkbLineString25D) else [
            geometry.GetGeometryRef(i) for i in range(geometry.GetGeometryCount())
        ]
        for line in lines:
            points = np.array(line.GetPoints(), dtype=np.float64)[:, :2]
            for a, b, value in parts:
                part = substring(points, a, b)
                if part is None:
                    continue
                piece = ogr.Geometry(ogr.wkbLineString)
                for x, y in part:
                    piece.AddPoint_2D(float(x), float(y))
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
        feature.SetGeometry(piece)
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


def histogram(mem) -> np.ndarray:
    """Cells per value, a strip at a time, so a 40,000-cell block is never copied whole."""
    band = mem.GetRasterBand(1)
    cols, rows = mem.RasterXSize, mem.RasterYSize
    out = np.zeros(256, np.int64)
    for top in range(0, rows, roads_sprout.STRIP_ROWS):
        out += np.bincount(band.ReadAsArray(0, top, cols, min(roads_sprout.STRIP_ROWS, rows - top)).ravel(), minlength=256)
    return out


def rows_query(paths: list[str], bounds) -> str:
    """The seed rows from `paths` whose bbox reaches into bounds, padded by one cell."""
    west, south, east, north = bounds
    files = ", ".join(f"'{p}'" for p in paths)
    return (
        f"SELECT class, rail_flags, ST_AsWKB(geometry) FROM read_parquet([{files}]) "
        f"WHERE bbox.xmin <= {east + PIXEL} AND bbox.xmax >= {west - PIXEL} "
        f"AND bbox.ymin <= {north + PIXEL} AND bbox.ymax >= {south - PIXEL}"
    )


def read_rows(con, query: str):
    return [(c, [dict(f) for f in (fl or [])], w) for c, fl, w in con.execute(query).fetchall()]


def burn_block(con, paths: list[str], bounds, work: Path, write) -> dict:
    """The sprout of one block from the seed files of it and its neighbours.

    `write(local)` stores the COG; a block with no rail cell writes none.
    """
    started = time.perf_counter()
    rows = read_rows(con, rows_query(paths, bounds))
    pieces = piece_geometries(rows)
    record = {"segments": len(rows), "pieces": len(pieces), "marked_cells": 0, "by_value": {}, "bytes": 0}
    if pieces:
        mem = burn(pieces, bounds)
        counts = histogram(mem)
        record["marked_cells"] = int(counts[1:].sum())
        record["by_value"] = {VALUES[v]: int(counts[v]) for v in VALUES if v and counts[v]}
        if record["marked_cells"]:
            local = work / "railways.tif"
            record["bytes"] = write_cog(mem, local)
            write(local)
            local.unlink()
        mem = None
    record["seconds"] = round(time.perf_counter() - started, 1)
    return record


def window(name: str) -> dict:
    import yaml

    bounds = tuple({b["name"]: b for b in yaml.safe_load((HERE / "boxes.yaml").read_text())["boxes"]}[name]["bounds"])
    started = time.perf_counter()
    con = roads_seed.connect()
    rows = read_rows(con, f"SELECT class, rail_flags, ST_AsWKB(geometry) FROM read_parquet('{DATA / 'seed' / (name + '.parquet')}')")
    pieces = piece_geometries(rows)
    mem = burn(pieces, bounds)
    counts = histogram(mem)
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
