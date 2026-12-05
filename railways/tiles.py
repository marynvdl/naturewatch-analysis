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

  python railways/tiles.py window gauteng                 data/railways/tiles/railways-gauteng.pmtiles
  python railways/tiles.py local --sources DIR --work DIR  the sharded global flow on a folder of block COGs
  python railways/tiles.py shard | merge --plan plan.json  Batch tasks, submitted by railways/batch.py

The render reuses roads/tiles.py (the warps and the pyramid). The global archive is built by tiles/shards.py,
one shard per zoom 5 tile that meets a block with rail, as roads and power lines are (`shard_layer` below).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import NamedTuple

import numpy as np

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "roads"))
sys.path.insert(0, str(HERE.parent / "tiles"))
sys.path.append(str(HERE))

import cropland  # noqa: E402  tiles/cropland.py
import pyramid  # noqa: E402
import rules  # noqa: E402
import seed as roads_seed  # noqa: E402
import shards  # noqa: E402  tiles/shards.py
import tiles as roads_tiles  # noqa: E402  roads/tiles.py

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
    import yaml  # not in the Batch container, which builds no window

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


# ---- the global archive in shards -------------------------------------------------------

CODE_VERSION = "1"


def tiles_scratch(recipe: dict = rules.RECIPE) -> str:
    return f"gs://nature-watch-bucket/scratch/railways/{recipe['id']}/tiles/"


def settings(recipe: dict = rules.RECIPE) -> dict:
    """Everything that changes a shard's bytes: the roads settings, marked as the railways encoding."""
    return {**roads_tiles.settings(recipe), "code": f"railways-{CODE_VERSION}"}


def archive_metadata(recipe: dict, config: dict) -> dict:
    """The roads metadata for a one-band sprout (name, release, attribution, licence, shades, the status values),
    with the rule the client decodes."""
    return {
        **roads_tiles.archive_metadata(recipe, config),
        "encoding": "red = status * 16 + shade; status 1 abandoned, 2 disused, 3 working; "
        f"shade 1-{config['share_steps']} in sqrt(share / {config['share_full']:g}), {config['share_steps']} at max zoom",
    }


def shard_layer(recipe: dict = rules.RECIPE) -> shards.ShardLayer:
    config = settings(recipe)
    steps, full = config["share_steps"], config["share_full"]
    return shards.ShardLayer(
        name=roads_tiles.archive_name(recipe),
        config=config,
        open_render=open_render,
        reduce=reduce,
        encode=lambda tile: encode(tile, steps, full),
        save_root=save_root,
        load_root=load_root,
        metadata=archive_metadata(recipe, config),
        source_bounds=lambda name: roads_tiles.block_cells([name])[name],
        shard_zoom=roads_tiles.SHARD_ZOOM,
        top_zoom=config["top_zoom"],
    )


def shard_plan(names) -> list[dict]:
    return roads_tiles.shard_plan(names)


def command_local(sources: Path, work: Path, shard_ids: list[str] | None = None) -> dict:
    """The sharded flow on a local folder of block COGs named like 30S_020E.tif, optionally only some shards.
    Nothing is published."""
    plan = shard_plan(sorted(path.stem for path in sources.glob("*.tif")))
    if shard_ids:
        plan = [s for s in plan if s["id"] in shard_ids]
    return shards.command_local(shard_layer(), plan, sources, work)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("window", "local", "shard", "merge"))
    parser.add_argument("name", nargs="?", help="window: a window in boxes.yaml")
    parser.add_argument("--plan", type=Path, help="shard, merge: the plan written by railways/batch.py submit")
    parser.add_argument("--work", type=Path, default=Path("/tmp/work"))
    parser.add_argument("--sources", type=Path, help="local: folder of block COGs")
    parser.add_argument("--shards", help="local: only these shards, for example 5-18-18,5-17-16")
    parser.add_argument("--verify-samples", type=int, default=0)
    args = parser.parse_args()
    recipe = rules.RECIPE
    if args.command == "window":
        if not args.name:
            parser.error("window needs a name")
        build(args.name)
    elif args.command == "local":
        ids = [s for s in (args.shards or "").split(",") if s]
        print(json.dumps(command_local(args.sources, args.work, ids)))
    else:
        if os.environ.get(roads_tiles.BATCH_ENV) != "1":
            raise SystemExit("shard and merge run as Batch tasks. From this computer: python railways/batch.py submit tiles")
        plan = json.loads(args.plan.read_text())
        sprout = recipe["sprout"]["path"].rstrip("/")
        if args.command == "shard":
            shard = plan["shards"][int(os.environ.get("BATCH_TASK_INDEX", "0"))]
            shards.run_shard(shard_layer(recipe), shard, args.work, tiles_scratch(recipe), sprout + "/blocks/")
        else:
            shards.run_merge(
                shard_layer(recipe), plan["shards"], args.work, tiles_scratch(recipe), recipe["tiles"]["path"],
                roads_tiles.sprout_vrt(recipe), args.verify_samples,
            )


if __name__ == "__main__":
    main()
