#!/usr/bin/env python3
"""Raster PMTiles for railways from the railways sprout: the share of rail and its status at every zoom.

A tile is a 512 px palette PNG. Red carries the value. Index 0 is transparent. One rule at every zoom:

  red = status × 16 + shade     status 1 abandoned, 2 disused, 3 working: the highest under the pixel.
                                shade k = 1..steps, k = max(1, round(√(share / full) × steps)), share the
                                fraction of sprout cells under the pixel that are rail cells.
                                At the top zoom the shade is `steps`, a solid line.

The client reads status = red >> 4 and shade = red & 15. A parent's share is the mean of its four children's,
an absent child counting as 0, as roads; its status is the highest of theirs. A tile with no rail is not stored.
The user chose on 4 December 2026 to carry the status below the top zoom, so an abandoned line stays apart.

  python railways/tiles.py gauteng      data/railways/tiles/railways-gauteng.pmtiles

The render reuses roads/tiles.py (the warps and the pyramid). The global sharded build (task 03) hands
`open_render`, `reduce`, `encode` and the root save and load below to tiles/shards.py.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import NamedTuple

import numpy as np
import yaml

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "roads"))
sys.path.insert(0, str(HERE.parent / "tiles"))
sys.path.append(str(HERE))

import cropland  # noqa: E402  tiles/cropland.py
import pyramid  # noqa: E402
import rules  # noqa: E402
import seed as roads_seed  # noqa: E402
import tiles as roads_tiles  # noqa: E402

DATA = HERE.parent / "data" / "railways"
TILES = rules.RECIPE["tiles"]
TOP_ZOOM = TILES["max_zoom"]
SHARE_STEPS = TILES["share_steps"]
SHARE_FULL = TILES["share_full"]
SIZE = roads_tiles.SIZE
STATUSES = sorted(rules.STATUS_NAMES)  # 1, 2, 3


class RailTile(NamedTuple):
    share: np.ndarray  # float32, 0–1
    status: np.ndarray  # uint8, 0 none, else the highest status under the pixel
    zoom: int


def red(status: int, shade: int) -> int:
    return status * 16 + shade


def reds(steps: int = SHARE_STEPS) -> list[int]:
    """Palette index -> red. Index 0 is transparent; then (status, shade) in order."""
    return [0] + [red(s, k) for s in STATUSES for k in range(1, steps + 1)]


def index_of(status: np.ndarray, shade: np.ndarray, steps: int = SHARE_STEPS) -> np.ndarray:
    return np.where(status > 0, (status.astype(np.int32) - 1) * steps + shade, 0).astype(np.uint8)


def encode(tile: RailTile, steps: int = SHARE_STEPS, full: float = SHARE_FULL) -> bytes:
    if tile.zoom == TOP_ZOOM:
        shade = np.where(tile.status > 0, steps, 0).astype(np.uint8)
    else:
        shade = roads_tiles.shade_index(tile.share, steps, full)
    return roads_tiles.palette_png(index_of(tile.status, shade, steps), reds(steps))


def reduce(children: dict) -> RailTile | None:
    share = np.zeros((SIZE * 2, SIZE * 2), dtype=np.float32)
    status = np.zeros((SIZE * 2, SIZE * 2), dtype=np.uint8)
    zoom = None
    for (dx, dy), child in children.items():
        share[dy * SIZE : (dy + 1) * SIZE, dx * SIZE : (dx + 1) * SIZE] = child.share
        status[dy * SIZE : (dy + 1) * SIZE, dx * SIZE : (dx + 1) * SIZE] = child.status
        zoom = child.zoom - 1
    share = share.reshape(SIZE, 2, SIZE, 2).mean(axis=(1, 3))
    if not np.any(share > 0):
        return None
    return RailTile(share, status.reshape(SIZE, 2, SIZE, 2).max(axis=(1, 3)), zoom)


def open_render(sprout_path: str | Path):
    """render(z, x, y) at the top zoom. roads/tiles.py warps the one-band sprout as a level with no surface:
    its code 3 × (status − 1) + 1 under `max` decodes back to the highest status."""
    road_render = roads_tiles.layer(sprout_path)

    def render(z: int, x: int, y: int) -> RailTile | None:
        tile = road_render(z, x, y)
        if tile is None:
            return None
        code = tile.code.astype(np.int16)
        status = np.where(code > 0, (code - 1) // 3 + 1, 0).astype(np.uint8)
        return RailTile(tile.share, status, z)

    render.source = road_render.source
    return render


def save_root(tile: RailTile) -> dict:
    return {"share": tile.share, "status": tile.status, "zoom": np.array(tile.zoom)}


def load_root(arrays: dict) -> RailTile:
    return RailTile(arrays["share"], arrays["status"], int(arrays["zoom"]))


def bounds_of(name: str):
    return tuple({b["name"]: b for b in yaml.safe_load((HERE / "boxes.yaml").read_text())["boxes"]}[name]["bounds"])


def build(name: str) -> dict:
    """A window archive, as roads/tiles.py build, with the railways render, reduce and encode."""
    started = time.perf_counter()
    bounds = bounds_of(name)
    dest = DATA / "tiles" / f"railways-{name}.pmtiles"
    dest.parent.mkdir(parents=True, exist_ok=True)
    render = open_render(DATA / "sprout" / f"{name}.tif")
    entries: list[pyramid.Entry] = []
    roots = {}
    for x, y in cropland.tiles_covering(bounds, roads_tiles.SHARD_ZOOM):
        value = pyramid.build_subtree((roads_tiles.SHARD_ZOOM, x, y), TOP_ZOOM, render, reduce, encode, entries)
        if value is not None:
            roots[(x, y)] = value
    entries += pyramid.upper_levels(roots, roads_tiles.SHARD_ZOOM, reduce, encode)
    entries.sort(key=lambda entry: entry[0])
    metadata = {"name": "railways", "format": "png", "type": "overlay", "description": __doc__.split("\n\n")[1]}
    written = pyramid.write_archive(entries, dest, pyramid.archive_header(bounds, 0, TOP_ZOOM), metadata)
    by_zoom: dict[int, dict] = {}
    for tile_id, data in entries:
        z = pyramid.tileid_to_zxy(tile_id)[0]
        stat = by_zoom.setdefault(z, {"tiles": 0, "bytes": 0, "largest": 0})
        stat["tiles"] += 1
        stat["bytes"] += len(data)
        stat["largest"] = max(stat["largest"], len(data))
    record = {
        "archive": dest.name, **written, "zooms": {str(z): by_zoom[z] for z in sorted(by_zoom)},
        "wall_seconds": round(time.perf_counter() - started, 1), "peak_memory_bytes": roads_seed.peak_memory_bytes(),
    }
    print(json.dumps(record))
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name")
    args = parser.parse_args()
    build(args.name)


if __name__ == "__main__":
    main()
