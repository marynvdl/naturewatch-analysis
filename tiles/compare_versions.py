#!/usr/bin/env python3
"""Compare two share archives of one year, where the second has corrections applied.

  python tiles/compare_versions.py --before v3.pmtiles --after v4.pmtiles --recipe cookbook/recipes/cropland-2024-v4.yaml

From the shard zoom up, the archives must hold the same tile ids, and a tile that touches no correction must be
the same bytes. At the solid zoom no cropland may be left in a cell that lies well inside a correction.
Zooms below the shard zoom are only counted, since every one of them is made from many shards.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np  # noqa: E402

import corrections  # noqa: E402
import cropland  # noqa: E402
import global_cropland as gc  # noqa: E402
import transcode  # noqa: E402
import verify_v3  # noqa: E402

WEB_MERCATOR = "EPSG:3857"


def mercator_shapes(fixes: list[corrections.Correction]) -> list:
    from osgeo import osr

    target = osr.SpatialReference()
    target.ImportFromEPSG(3857)
    transform = osr.CoordinateTransformation(corrections.wgs84(), target)
    shapes = []
    for item in fixes:
        shape = item.geometry.Clone()
        shape.Transform(transform)
        shapes.append(shape)
    return shapes


def well_inside(fixes: list[corrections.Correction], z: int, x: int, y: int, size: int) -> np.ndarray:
    """Cells of a tile inside a correction, and more than one cell away from any edge."""
    from osgeo import osr

    west, south, east, north = cropland.tile_bounds_3857(z, x, y)
    cell = (east - west) / size
    pad = 2
    transform = (west - pad * cell, cell, 0, north + pad * cell, 0, -cell)
    spatial = osr.SpatialReference()
    spatial.ImportFromEPSG(3857)
    side = size + 2 * pad
    result = np.zeros((side, side), dtype=bool)
    for shape in mercator_shapes(fixes):
        filled = corrections.inside([shape], transform, side, side, spatial.ExportToWkt())
        edge = corrections.inside([shape.GetBoundary()], transform, side, side, spatial.ExportToWkt(), touched=True)
        near = edge.copy()
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                near |= np.roll(edge, (dy, dx), axis=(0, 1))
        result |= filled & ~near
    return result[pad:-pad, pad:-pad]


def compare(
    before: Path, after: Path, fixes: list[corrections.Correction], shard_zoom: int, solid_zoom: int,
    explained: list[corrections.Correction] | None = None,
) -> dict:
    """`fixes` must leave no cropland inside them. A changed tile must touch one of `explained`, `fixes` by default.

    An update passes the corrections of both snapshots as `explained`, since a withdrawn one changes tiles too.
    """
    explained = fixes if explained is None else explained
    ids_a, off_a, len_a, get_a, _ = verify_v3.read_table(before)
    ids_b, off_b, len_b, get_b, _ = verify_v3.read_table(after)
    first = (4**shard_zoom - 1) // 3  # the first tile id of the shard zoom
    low_a, low_b = ids_a < first, ids_b < first
    problems = []
    missing = np.setdiff1d(ids_a[~low_a], ids_b[~low_b])
    extra = np.setdiff1d(ids_b[~low_b], ids_a[~low_a])
    if len(missing) or len(extra):
        problems.append(f"{len(missing)} tiles missing and {len(extra)} new from zoom {shard_zoom} up")

    common, at_a, at_b = np.intersect1d(ids_a, ids_b, assume_unique=True, return_indices=True)
    same_body: dict[tuple[int, int], bool] = {}
    changed = []
    for tile, i, j in zip(common.tolist(), at_a.tolist(), at_b.tolist()):
        key = (int(off_a[i]), int(off_b[j]))
        if key not in same_body:
            same_body[key] = get_a(key[0], int(len_a[i])) == get_b(key[1], int(len_b[j]))
        if not same_body[key]:
            changed.append((tile, i, j))

    by_zoom: dict[int, int] = {}
    untouched = []
    for tile, _i, _j in changed:
        z, x, y = verify_v3.tileid_to_zxy(tile)
        by_zoom[z] = by_zoom.get(z, 0) + 1
        if z >= shard_zoom and not corrections.touching(explained, gc.shard_bounds({"z": z, "x": x, "y": y})):
            untouched.append([z, x, y])
    if untouched:
        problems.append(f"{len(untouched)} changed tiles touch no correction, first {untouched[:5]}")

    where = {int(tile): k for k, tile in enumerate(ids_b.tolist())}
    inside = had = left = 0
    seen = set()
    for item in fixes:
        west, east, south, north = item.geometry.GetEnvelope()
        for x, y in cropland.tiles_covering((west, south, east, north), solid_zoom):
            tile = verify_v3.zxy_to_tileid(solid_zoom, x, y)
            if (x, y) in seen or tile not in where:
                continue
            seen.add((x, y))
            here = corrections.touching(fixes, gc.shard_bounds({"z": solid_zoom, "x": x, "y": y}), 0)
            if not here:
                continue
            values = transcode.share_values(get_b(int(off_b[where[tile]]), int(len_b[where[tile]])))
            mask = well_inside(here, solid_zoom, x, y, values.shape[0])
            inside += int(mask.sum())
            left += int((mask & (values > 0)).sum())
            k = int(np.searchsorted(ids_a, tile))
            if k < len(ids_a) and ids_a[k] == tile:
                old = transcode.share_values(get_a(int(off_a[k]), int(len_a[k])))
                had += int((mask & (old > 0)).sum())
    if left:
        problems.append(f"{left} cells inside corrections still show cropland at zoom {solid_zoom}")
    return {
        "tiles_before": len(ids_a), "tiles_after": len(ids_b), "tiles_changed": len(changed),
        "changed_by_zoom": {str(z): n for z, n in sorted(by_zoom.items())},
        "corrections": len(fixes), "cells_inside": inside, "cropland_cells_before": had, "cropland_cells_after": left,
        "problems": problems,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--after", type=Path, required=True)
    parser.add_argument("--recipe", type=Path, required=True)
    parser.add_argument("--snapshot", type=Path, help="a local copy of the recipe's snapshot")
    args = parser.parse_args()
    recipe = cropland.load_recipe(args.recipe)
    block = recipe["corrections"]
    if args.snapshot:
        fixes = corrections.load(args.snapshot, block["sha256"], int(recipe["year"]))
    else:
        fixes = gc.load_corrections(recipe, gc.ROOT / "data" / "tiles" / recipe["id"])
    result = compare(args.before, args.after, fixes, gc.SHARD_ZOOM, int(recipe["tiles"]["solid_zoom"]))
    print(json.dumps(result, indent=2))
    if result["problems"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
