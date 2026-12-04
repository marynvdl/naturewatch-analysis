#!/usr/bin/env python3
"""The global Overture base/water seed and the dams and water-works sprouts as Batch jobs in europe-west1.

The 648 blocks of 10° are split into at most 20 runs of similar weight, one Batch task each, as roads and energy.
Each block writes its output, then a JSON record, so a rerun skips finished blocks. One sprout task writes both
sprouts, so each seed block is read once. The Global Dam Watch seed is written on the laptop (water/seed.py gdw-seed).
The paths are dams-2026-10-v3's (task 03c): the seed adds the water polygons, ponds and lakes an OpenStreetMap dam
touches, reading the Energy seed's dams of each block and its neighbours (task 03b), and those named as a dam,
reservoir or pond (task 03c). Versions 1 and 2 are kept as published.

  python water/batch.py submit seed --pilot 10N_100E             print the pilot job, submit nothing
  python water/batch.py submit seed --pilot 10N_100E --approved  submit it
  python water/batch.py submit seed --approved                   every block
  python water/batch.py submit sprout --approved                 every block, after every seed block has a record
  python water/batch.py submit sprout --layers dams --approved   only the dams sprout (task 03b); water-works v1 is kept
  python water/batch.py lakes [--upload]                         the Global Dam Watch reservoirs drawn as lakes, from
                                                                 the local water seed (data/water/seed-v3, else
                                                                 seed-v2: their tagged reservoirs are the same)
  python water/batch.py collect [--layers dams]                  the VRTs and STAC files, after every sprout block
  python water/batch.py records seed|sprout [--pilot] [--layers dams]   totals from the records written so far
  python water/batch.py submit tiles --pilot 10N_100E,30S_030E [--approved]   those blocks' archive, to scratch
  python water/batch.py submit tiles --approved                  water.pmtiles: every block, one Tippecanoe run

The archive is one task on the places Tippecanoe image, as energy's power-sites: each block writes the features stored
in it, reading its neighbours for the dam match, then Tippecanoe runs once with water/tiles.py's flags.

A sprout block reads the water seed and the Energy infrastructure seed of itself and its eight neighbours, and the
whole Global Dam Watch seed. A seed pilot writes to the seed path, as the full run would. A sprout pilot writes to the
scratch prefix, because its neighbours' water seed blocks may not exist yet. The helpers are roads/batch.py's.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "roads"))
sys.path.append(str(HERE))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


rb = _load("roads_batch", ROOT / "roads" / "batch.py")  # records, uploads, VRT, STAC, wheel, job spec
gcs, blocks = rb.gcs, rb.blocks

import rules  # noqa: E402  water/rules.py

wseed = _load("water_seed", HERE / "seed.py")
wsprout = _load("water_sprout", HERE / "sprout.py")


def tiles_module():
    """water/tiles.py, which needs tiles/pyramid.py: only the tiles job ships it."""
    return sys.modules.get("water_tiles") or _load("water_tiles", HERE / "tiles.py")

TASKS = rb.TASKS
RECIPES = {"dams": rules.DAMS, "water-works": rules.WORKS}
# roads/batch.py's path helpers read recipe["seed"]["path"].
WATER = {"seed": rules.DAMS["seed"]["water"]}
INFRA = {"seed": rules.DAMS["seed"]["infrastructure"]}
GDW_PATH = rules.DAMS["seed"]["gdw"]["path"]
GDW_PARTS = ("barriers", "reservoirs")
SOURCE = {"path": wseed.THEMES["water"], "s3_region": "us-west-2", "release": wseed.RELEASE}
INFRA_SUBTYPES = ("water", "utility")
DATA = ROOT / "data" / "water"
CODE_FILES = (
    "water/batch.py", "water/rules.py", "water/seed.py", "water/sprout.py",
    "roads/batch.py", "roads/blocks.py", "roads/seed.py", "roads/sprout.py", "sprout/cropland.py",
)
RECIPE_COPIES = [f"cookbook/recipes/{r['id']}.json" for r in RECIPES.values()]
TILE_CODE_FILES = (*CODE_FILES, "water/tiles.py", *rb.TILE_CODE_FILES)
TILES_IMAGE = "europe-west1-docker.pkg.dev/nature-watch-387210/places/places-tippecanoe:2.79.0"  # GDAL 3.11.4, Tippecanoe 2.79.0
CACHE_CONTROL = "public, max-age=31536000, immutable"  # as tiles/shards.py
SHAPES = {
    "seed": {**rb.SHAPES["seed"]},
    # Four 40,000 × 40,000 byte bands, two at a time: 3.2 GB, plus DuckDB.
    "sprout": {**rb.SHAPES["sprout"]},
    # One task: the features of every block, then Tippecanoe, as energy's power-sites.
    "tiles": {
        "machine": "e2-standard-8",
        "cpu_milli": "8000",
        "memory_mib": "30720",
        "duckdb_memory": "12GB",
        "disk_gb": 100,
        "disk_type": "pd-standard",
        "max_run_seconds": 6 * 3600,
        "max_retries": 1,
    },
}


def scratch() -> str:
    return "gs://nature-watch-bucket/scratch/water/"


def sprout_object(layer: str, block: str, suffix: str, pilot: bool = False) -> str:
    if pilot:
        return gcs.gs_join(scratch(), f"pilot/{layer}/{block}.{suffix}")
    return rb.sprout_object(RECIPES[layer], block, suffix)


def record_object(block: str, pilot: bool) -> str:
    """One record per block for both sprouts, written after both COGs, beside the dams blocks."""
    return sprout_object("dams", block, "json", pilot)


# ---- seed task -----------------------------------------------------------------------


def has_dams(record: dict) -> bool:
    """An Energy seed block with water rows, which may hold OpenStreetMap dams."""
    return bool(record.get("by_subtype", {}).get("water"))


def load_dams(con, block: str, cache: Path, keep: set[str]) -> tuple[str | None, list[str]]:
    """A temporary table of the OpenStreetMap dams of the block and its neighbours, from the Energy seed, or None."""
    found, _ = rb.neighbour_seeds(INFRA, block, False)
    found = [(n, r) for n, r in found if has_dams(r)]
    names = {n for n, _ in found} | keep
    for path in cache.glob("*.parquet"):
        if path.stem not in names:
            path.unlink()
    if not found:
        return None, []
    paths = [str(rb.fetch_seed(INFRA, n, r, cache)) for n, r in found]
    rule = rules.DAMS["dams"]["osm_dams"]
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE block_dams AS SELECT geometry FROM read_parquet([{', '.join(repr(p) for p in paths)}]) "
        f"WHERE subtype = '{rule['subtype']}' AND class IN ({rules.quoted(rule['classes'])})"
    )
    if not con.execute("SELECT count(*) FROM block_dams").fetchone()[0]:
        return None, [n for n, _ in found]
    return "block_dams", [n for n, _ in found]


def run_seed(plan: dict, work: Path) -> None:
    """Version 2: version 1's rows, and the water polygons, ponds and lakes an OpenStreetMap dam touches."""
    rb.require_batch()
    work.mkdir(parents=True, exist_ok=True)
    cache = work / "seed-infra"
    cache.mkdir(parents=True, exist_ok=True)
    con = rb.seedmod.connect(work, SHAPES["seed"]["duckdb_memory"])
    con.execute(f"SET s3_region='{SOURCE['s3_region']}'")
    source = f"read_parquet('{SOURCE['path']}')"
    order = rb.task_blocks(plan)
    for position, block in enumerate(order):
        data, record_path = rb.seed_object(WATER, block, "parquet"), rb.seed_object(WATER, block, "json")
        if rb.is_complete(rb.read_record(record_path), data):
            print(f"skip {block}: already written", flush=True)
            continue
        keep = {order[position + 1], *blocks.neighbours(order[position + 1])} if position + 1 < len(order) else set()
        dams, dam_blocks = load_dams(con, block, cache, keep)
        local = work / f"{block}.parquet"
        result = wseed.write_block(con, source, blocks.bounds(block), local, dams)
        result["dam_blocks"] = dam_blocks
        if result["rows"]:
            rb.upload(local, data)
            local.unlink()
        record = {
            "block": block, "release": SOURCE["release"], **result,
            "peak_memory_bytes": rb.seedmod.peak_memory_bytes(),
            "written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        rb.write_record(record_path, record)
        print(json.dumps(record), flush=True)


# ---- sprout task ---------------------------------------------------------------------


def plan_layers(plan: dict) -> list[str]:
    """The sprouts a sprout plan writes. Task 03b rewrites only dams; water-works v1 is kept."""
    return plan.get("layers", list(RECIPES))


def sprout_complete(record: dict | None, block: str, pilot: bool, layers) -> bool:
    if record is None:
        return False
    return all(layer in record["layers"] and rb.is_complete(record["layers"][layer], sprout_object(layer, block, "tif", pilot))
               for layer in layers)


def infra_rows(record: dict) -> int:
    """The Energy seed rows a water sprout may keep: the water and utility subtypes."""
    return sum(record.get("by_subtype", {}).get(s, 0) for s in INFRA_SUBTYPES)


def needed(found: list[tuple[str, dict]], infra: bool) -> list[tuple[str, dict]]:
    """The seed blocks worth fetching: an infrastructure block only when it has water or utility rows."""
    return [(name, r) for name, r in found if (infra_rows(r) if infra else r.get("rows"))]


LAKES_PATH = gcs.gs_join(WATER["seed"]["path"], "natural-lakes.parquet")
LOCAL_LAKES = DATA / "natural-lakes.parquet"


def fetch_gdw(work: Path) -> dict[str, str]:
    """The Global Dam Watch seed and the natural lakes list beside the water seed, as local files."""
    out = {}
    for part, remote in [(p, gcs.gs_join(GDW_PATH, f"{p}.parquet")) for p in GDW_PARTS] + [("lakes", LAKES_PATH)]:
        local = work / "gdw" / f"{part}.parquet"
        local.parent.mkdir(parents=True, exist_ok=True)
        if not local.exists():
            gcs.vsi_copy(gcs.gs_to_vsi(remote), str(local))
        out[part] = str(local)
    return out


def command_lakes(upload: bool) -> None:
    """Write the natural lakes list from the local Global Dam Watch seed and water seed, and upload it if asked."""
    import duckdb

    seed_dir = next(d for d in (DATA / "seed-v3", DATA / "seed-v2") if d.exists())
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial")
    sql = rules.natural_lakes_query(f"read_parquet('{DATA / 'gdw-seed' / 'reservoirs.parquet'}')",
                                    f"read_parquet('{seed_dir}/*.parquet')")
    con.execute(f"COPY ({sql} ORDER BY 1) TO '{LOCAL_LAKES}' (FORMAT parquet)")
    rows = con.execute(f"SELECT count(*) FROM '{LOCAL_LAKES}'").fetchone()[0]
    print(json.dumps({"lakes": rows, "seed": seed_dir.name, "file": str(LOCAL_LAKES)}))
    if upload:
        subprocess.run(["gcloud", "storage", "cp", str(LOCAL_LAKES), LAKES_PATH], check=True)
        print(f"uploaded {LAKES_PATH}")


def run_sprout(plan: dict, work: Path, pilot: bool) -> None:
    rb.require_batch()
    caches = {"infra": work / "seed-infra", "water": work / "seed-water"}
    for cache in caches.values():
        cache.mkdir(parents=True, exist_ok=True)
    con = rb.seedmod.connect(work, SHAPES["sprout"]["duckdb_memory"])
    gcs.gdal.SetCacheMax(256 * 1024 * 1024)
    gdw = fetch_gdw(work)
    order = rb.task_blocks(plan)
    wanted = plan_layers(plan)
    for position, block in enumerate(order):
        record_path = record_object(block, pilot)
        if sprout_complete(rb.read_record(record_path), block, pilot, wanted):
            print(f"skip {block}: already written", flush=True)
            continue
        started = time.perf_counter()
        infra_found, infra_missing = rb.neighbour_seeds(INFRA, block, False)
        water_found, water_missing = rb.neighbour_seeds(WATER, block, pilot)
        infra_found, water_found = needed(infra_found, True), needed(water_found, False)
        keep = set()
        if position + 1 < len(order):
            keep = {order[position + 1], *blocks.neighbours(order[position + 1])}
        paths = {}
        for kind, found, recipe in (("infra", infra_found, INFRA), ("water", water_found, WATER)):
            names = {name for name, _ in found} | keep
            for path in caches[kind].glob("*.parquet"):
                if path.stem not in names:
                    path.unlink()
            paths[kind] = [str(rb.fetch_seed(recipe, name, r, caches[kind])) for name, r in found]
        fetched = time.perf_counter() - started
        bounds = blocks.bounds(block)
        layers = {layer: {"features": 0, "marked_cells": 0, "by_value": {}, "bytes": 0} for layer in wanted}
        if paths["infra"] or paths["water"] or wsprout_has_gdw(con, gdw, bounds):
            sources = wsprout.block_sources(con, paths["infra"], paths["water"], gdw, bounds)
            layers = wsprout.burn_block(con, sources, bounds, work,
                                        lambda layer, local: rb.upload(local, sprout_object(layer, block, "tif", pilot)), wanted)
        pixel = rules.DAMS["grid"]["pixel_size_deg"]
        west, north, cols, rows = wsprout.roads_sprout.snapped(bounds, pixel, tuple(rules.DAMS["grid"]["origin"]))
        record = {
            "block": block, "layers": layers, "width": cols, "height": rows, "transform": [west, pixel, 0, north, 0, -pixel],
            "infra_blocks": [n for n, _ in infra_found], "water_blocks": [n for n, _ in water_found],
            "seed_missing": sorted(set(infra_missing) | set(water_missing)),
            "fetch_seconds": round(fetched, 1), "seconds": round(time.perf_counter() - started, 1),
            "peak_memory_bytes": rb.seedmod.peak_memory_bytes(),
            "written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        rb.write_record(record_path, record)
        print(json.dumps(record), flush=True)


def wsprout_has_gdw(con, gdw: dict[str, str], bounds) -> bool:
    """A block with no OpenStreetMap water may still hold a Global Dam Watch dam or reservoir."""
    where = wsprout.bbox_filter(bounds)
    return any(con.execute(f"SELECT count(*) FROM read_parquet('{gdw[p]}') WHERE {where}").fetchone()[0] for p in GDW_PARTS)


# ---- tiles ---------------------------------------------------------------------------


def tiles_scratch() -> str:
    return gcs.gs_join(scratch(), "tiles/")


def gdw_home_blocks() -> set[str]:
    """Blocks that hold the bbox centre of a Global Dam Watch dam or reservoir, from the local GDW seed."""
    import duckdb

    con = duckdb.connect()
    out = set()
    for part in GDW_PARTS:
        path = DATA / "gdw-seed" / f"{part}.parquet"
        for x, y in con.execute(
            f"SELECT DISTINCT floor((bbox.xmin + bbox.xmax) / 20) * 10, floor((bbox.ymin + bbox.ymax) / 20) * 10 FROM read_parquet('{path}')"
        ).fetchall():
            out.add(blocks.of_point(float(x) + 5, float(y) + 5))
    return out


def tiles_plan(pilot: str | None) -> dict:
    """Every block that stores a feature: water seed rows, Energy water or utility rows, or a Global Dam Watch centre."""
    if pilot:
        names = pilot.split(",")
        for name in names:
            blocks.corner(name)
        return {"kind": "tiles", "blocks": names, "pilot": True}
    water, infra = seed_records(), infra_records()
    gdw = gdw_home_blocks()
    kept = [b for b in blocks.all_blocks()
            if water.get(b, {}).get("rows") or infra_rows(infra.get(b, {})) or b in gdw]
    return {"kind": "tiles", "blocks": kept, "pilot": False}


def tiles_dest(plan: dict) -> str:
    if plan["pilot"]:
        return gcs.gs_join(tiles_scratch(), f"pilot/water-{'-'.join(plan['blocks'])}.pmtiles")
    return rules.DAMS["tiles"]["path"]


def run_tiles(plan: dict, work: Path) -> dict:
    """Write the features of each block, their GeoJSON, one Tippecanoe archive, then publish it."""
    import subprocess

    rb.require_batch()
    wtiles = tiles_module()
    import global_cropland as store  # tiles/global_cropland.py: upload, cache header, Range check
    started = time.perf_counter()
    work.mkdir(parents=True, exist_ok=True)
    caches = {"infra": work / "seed-infra", "water": work / "seed-water"}
    for cache in caches.values():
        cache.mkdir(parents=True, exist_ok=True)
    con = rb.seedmod.connect(work, SHAPES["tiles"]["duckdb_memory"])
    gdw = fetch_gdw(work)
    geojson = work / "water.geojsons"
    written, by_block = 0, {}
    order = plan["blocks"]
    with geojson.open("w") as handle:
        for position, block in enumerate(order):
            infra_found, _ = rb.neighbour_seeds(INFRA, block, False)
            water_found, _ = rb.neighbour_seeds(WATER, block, plan["pilot"])
            infra_found = [(n, r) for n, r in needed(infra_found, True)
                           if n == block or r.get("by_subtype", {}).get("water")]  # a neighbour lends only its dams
            water_found = [(n, r) for n, r in needed(water_found, False) if n == block]
            keep = {order[position + 1], *blocks.neighbours(order[position + 1])} if position + 1 < len(order) else set()
            local = {}
            for kind, found, recipe in (("infra", infra_found, INFRA), ("water", water_found, WATER)):
                names = {name for name, _ in found} | keep
                for path in caches[kind].glob("*.parquet"):
                    if path.stem not in names:
                        path.unlink()
                local[kind] = {name: str(rb.fetch_seed(recipe, name, r, caches[kind])) for name, r in found}
            sources = wtiles.block_sources(
                con, blocks.bounds(block), local["infra"].get(block), [p for n, p in local["infra"].items() if n != block],
                local["water"].get(block), gdw)
            dams, works = work / "dams.parquet", work / "works.parquet"
            rows = wtiles.write_block_features(con, sources, dams, works)
            by_block[block] = rows
            for feature in wtiles.features_from(dams, works, con):
                handle.write(json.dumps(feature) + "\n")
                written += 1
            print(f"{block}: {rows}, {written} features so far", flush=True)
    read = time.perf_counter()
    archive = work / "water.pmtiles"
    subprocess.run(wtiles.tippecanoe_args(geojson, archive), check=True)
    built = time.perf_counter()
    by_zoom: dict[int, dict] = {}
    for (z, _x, _y), data in wtiles.pyramid.read_archive(archive):
        stat = by_zoom.setdefault(z, {"tiles": 0, "bytes": 0, "largest": 0})
        stat["tiles"] += 1
        stat["bytes"] += len(data)
        stat["largest"] = max(stat["largest"], len(data))
    zooms = sorted(by_zoom)
    if not zooms or zooms[0] > wtiles.MIN_ZOOM or zooms[-1] < wtiles.MAX_ZOOM:
        raise SystemExit(f"the archive holds zooms {zooms}, expected {wtiles.MIN_ZOOM}–{wtiles.MAX_ZOOM}")
    dest = tiles_dest(plan)
    if not plan["pilot"] and store.exists(dest):
        raise SystemExit(f"{dest} exists: not overwritten")
    store.upload_archive(archive, dest)
    result = {
        "archive": dest, "blocks": len(order), "features_written": written,
        "rows": {k: sum(r[k] for r in by_block.values()) for k in ("dams", "works")},
        "bytes": archive.stat().st_size, "zooms": {str(z): by_zoom[z] for z in zooms},
        "read_seconds": round(read - started, 1), "tippecanoe_seconds": round(built - read, 1),
    }
    if not plan["pilot"]:
        store.set_cache_control(dest, CACHE_CONTROL)
        result["range_check"] = store.check_range(dest)
        result["cache_control"] = CACHE_CONTROL
    result.update(wall_seconds=round(time.perf_counter() - started, 1), peak_memory_bytes=rb.seedmod.peak_memory_bytes(),
                  written=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    record = gcs.gs_join(tiles_scratch(), ("pilot/" if plan["pilot"] else "") + f"water-{'-'.join(order) if plan['pilot'] else 'all'}.json")
    store.write_json(record, result)
    print("tiles " + json.dumps(result), flush=True)
    return result


# ---- collect -------------------------------------------------------------------------


def stac_recipe(layer: str) -> dict:
    """The recipe in the shape roads' VRT and STAC writers read: one `source`. Dams has two, named together."""
    recipe = RECIPES[layer]
    if "source" in recipe:
        return recipe
    sources = list(recipe["sources"].values())
    return {**recipe, "source": {
        "release": "; ".join(f"{s['name']} {s['release']}" for s in sources),
        "attribution": "; ".join(s["attribution"] for s in sources),
        "licence": " AND ".join(s["licence"] for s in sources),
    }}


def layer_records(records: list[dict], layer: str) -> list[dict]:
    return [{**{k: r[k] for k in ("block", "width", "height", "transform")}, "bytes": r["layers"][layer]["bytes"]} for r in records]


def sprout_records(pilot: bool = False) -> dict[str, dict]:
    prefix = gcs.gs_join(scratch(), "pilot/dams/") if pilot else gcs.gs_join(rules.DAMS["sprout"]["path"], "blocks/")
    return rb.fetch_records(prefix, DATA / "collect" / "sprout-records")


def command_collect(layers: list[str]) -> None:
    work = DATA / "collect"
    records = sprout_records()
    missing = [b for b in blocks.all_blocks() if b not in records]
    if missing:
        raise SystemExit(f"{len(missing)} sprout blocks have no record, for example {missing[0]}")
    ordered = [records[b] for b in blocks.all_blocks()]
    for layer in layers:
        recipe = stac_recipe(layer)
        out = work / layer
        out.mkdir(parents=True, exist_ok=True)
        per_layer = layer_records(ordered, layer)
        vrt = out / f"{rb.stem(recipe)}.vrt"
        vrt.write_text(rb.vrt_text(recipe, per_layer, ("kind",)))
        collection, item = rb.stac_documents(recipe, per_layer, ("kind",))
        (out / "collection.json").write_text(json.dumps(collection, indent=2) + "\n")
        (out / f"{recipe['sprout']['id']}.json").write_text(json.dumps(item, indent=2) + "\n")
        for path in (vrt, out / "collection.json", out / f"{recipe['sprout']['id']}.json"):
            gcs.upload_with_gcloud(path, gcs.gs_join(recipe["sprout"]["path"], path.name))
    print(json.dumps(totals("sprout", ordered, layers)))


def totals(kind: str, records, layers=tuple(RECIPES)) -> dict:
    records = list(records)
    out: dict = {"blocks": len(records)}
    if kind == "seed":
        out["with_data"] = sum(1 for r in records if r.get("rows"))
        for key in ("rows", "bytes", "seconds"):
            out[key] = round(sum(r.get(key, 0) for r in records), 1)
        summed: dict[str, int] = {}
        for r in records:
            for k, v in r.get("by_class", {}).items():
                summed[k] = summed.get(k, 0) + v
        out["by_class"] = dict(sorted(summed.items(), key=lambda kv: -kv[1]))
        out["touched_rows"] = sum(r.get("touched_rows", 0) for r in records)
    else:
        for layer in layers:
            items = [r["layers"][layer] for r in records]
            by_value: dict[str, int] = {}
            for item in items:
                for k, v in item["by_value"].items():
                    by_value[k] = by_value.get(k, 0) + v
            out[layer] = {
                "with_data": sum(1 for i in items if i["bytes"]),
                **{key: round(sum(i.get(key, 0) for i in items), 1) for key in ("features", "marked_cells", "bytes", "seconds")},
                "by_value": by_value,
            }
        out["seconds"] = round(sum(r["seconds"] for r in records), 1)
        out["fetch_seconds"] = round(sum(r["fetch_seconds"] for r in records), 1)
    out["peak_memory_bytes_max"] = max((r.get("peak_memory_bytes", 0) for r in records), default=0)
    return out


# ---- submit --------------------------------------------------------------------------


def seed_records() -> dict[str, dict]:
    return rb.fetch_records(WATER["seed"]["path"], DATA / "collect" / "seed-records")


def infra_records() -> dict[str, dict]:
    return rb.fetch_records(INFRA["seed"]["path"], DATA / "collect" / "infra-records")


def sprout_weights(water: dict[str, dict], infra: dict[str, dict]) -> dict[str, float]:
    """Rows a block reads with its neighbours. A block with any burns four 1.6 billion-cell bands, however few."""
    rows = {b: water.get(b, {}).get("rows", 0) + infra_rows(infra.get(b, {})) for b in blocks.all_blocks()}
    weights = {b: sum(rows[n] for n in [b, *blocks.neighbours(b)]) for b in blocks.all_blocks()}
    return {b: (w + 4_000_000 if w else 0) for b, w in weights.items()}


def make_plan(kind: str, pilot: str | None, layers: list[str] | None = None) -> dict:
    extra = {"layers": layers} if kind == "sprout" and layers else {}
    if pilot:
        blocks.corner(pilot)
        return {"kind": kind, "groups": [[pilot]], "pilot": True, **extra}
    if kind == "seed":
        weights = blocks.footer_weights(json.loads((DATA / "footers-base-water.json").read_text()))
    else:
        seeds = seed_records()
        missing = [b for b in blocks.all_blocks() if b not in seeds]
        if missing:
            raise SystemExit(f"{len(missing)} seed blocks have no record, for example {missing[0]}: run the seed job first")
        weights = sprout_weights(seeds, infra_records())
    return {"kind": kind, "groups": blocks.groups(weights, TASKS, 20_000.0), "pilot": False, **extra}


def batch_job(prefix: str, kind: str, tasks: int, wheel: str, pilot: bool, plan_name: str) -> dict:
    import shards  # tiles/shards.py, on the path roads/batch.py adds

    command = f"python3 /tmp/in/water/batch.py run-{kind} --plan /tmp/in/{plan_name} --work /tmp/work" + (" --pilot-run" if pilot else "")
    code = TILE_CODE_FILES if kind == "tiles" else CODE_FILES
    script = shards.bootstrap(prefix, wheel, (*dict.fromkeys(code), *RECIPE_COPIES), plan_name) + command + "\n"
    spec = shards.job_spec(SHAPES[kind], script, tasks, TASKS, gcs.BATCH_ENV)
    if kind == "tiles":
        spec["taskGroups"][0]["taskSpec"]["runnables"][0]["container"]["imageUri"] = TILES_IMAGE
    return spec


def job_name(kind: str, pilot: str | None) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
    label = f"-pilot-{pilot.lower().replace('_', '-').replace(',', '-')}" if pilot else ""
    return f"water-2026-10-{kind}{label}-{stamp}"


def gdw_uploaded() -> bool:
    import subprocess

    listed = subprocess.run(["gcloud", "storage", "ls", GDW_PATH], capture_output=True, text=True).stdout
    lakes = subprocess.run(["gcloud", "storage", "ls", LAKES_PATH], capture_output=True, text=True).returncode == 0
    return lakes and all(gcs.gs_join(GDW_PATH, f"{p}.parquet") in listed.split() for p in GDW_PARTS)


def published(path: str) -> bool:
    import subprocess

    return subprocess.run(["gcloud", "storage", "ls", path], capture_output=True, text=True).returncode == 0


def command_submit(kind: str, pilot: str | None, approved: bool, layers: list[str] | None = None) -> None:
    if kind == "tiles":
        plan = tiles_plan(pilot)
        if not pilot and published(rules.DAMS["tiles"]["path"]):
            raise SystemExit(f"{rules.DAMS['tiles']['path']} exists: not overwritten")
    else:
        plan = make_plan(kind, pilot, layers)
    work = DATA / "batch"
    work.mkdir(parents=True, exist_ok=True)
    wheel = rb.duckdb_wheel(work)
    prefix = scratch()
    name = job_name(kind, pilot)
    plan_name = f"{name}.plan.json"
    tasks = 1 if kind == "tiles" else len(plan["groups"])
    config = batch_job(prefix, kind, tasks, wheel.name, bool(pilot), plan_name)
    copies = {}
    for relative, recipe in zip(RECIPE_COPIES, RECIPES.values()):
        copies[relative] = work / Path(relative).name
        copies[relative].write_text(json.dumps(recipe, default=str) + "\n")
    (work / "recipe.json").write_text(json.dumps(rules.DAMS, default=str) + "\n")  # the bootstrap fetches one
    (work / plan_name).write_text(json.dumps(plan) + "\n")
    config_path = work / f"{name}.json"
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    if kind == "tiles":
        print(f"job {name}: 1 task, {len(plan['blocks'])} blocks, spot {SHAPES[kind]['machine']}, image {TILES_IMAGE}")
    else:
        sizes = [len(g) for g in plan["groups"]]
        print(f"job {name}: {len(sizes)} task(s), {sum(sizes)} blocks, {min(sizes)}–{max(sizes)} a task, spot {SHAPES[kind]['machine']}")
    print(f"config {config_path}")
    print(f"status: gcloud batch jobs describe {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"tasks:  gcloud batch tasks list --job={name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"cancel: gcloud batch jobs delete {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    if kind == "seed":
        print(f"output: {WATER['seed']['path']}")
    elif kind == "tiles":
        print(f"output: {tiles_dest(plan)}")
    elif pilot:
        print(f"output: {gcs.gs_join(scratch(), 'pilot/')}")
    else:
        print(f"output: {', '.join(gcs.gs_join(RECIPES[l]['sprout']['path'], 'blocks/') for l in plan_layers(plan))}")
    if not approved:
        print("not submitted: pass --approved once the cost is approved")
        return
    if kind == "sprout" and not gdw_uploaded():
        raise SystemExit(f"no Global Dam Watch seed at {GDW_PATH}, or no {LAKES_PATH}: run python water/seed.py "
                         f"gdw-seed --upload and python water/batch.py lakes --upload")
    if kind == "tiles" and not gdw_uploaded():
        raise SystemExit(f"no Global Dam Watch seed at {GDW_PATH}, or no {LAKES_PATH}")
    for relative in dict.fromkeys(TILE_CODE_FILES if kind == "tiles" else CODE_FILES):
        gcs.upload_with_gcloud(ROOT / relative, prefix + "code/" + relative)
    for relative, local in copies.items():
        gcs.upload_with_gcloud(local, prefix + "code/" + relative)
    for path in (work / "recipe.json", work / plan_name, wheel):
        gcs.upload_with_gcloud(path, prefix + "code/" + path.name)
    gcs.gcloud(["services", "enable", "batch.googleapis.com"])
    gcs.gcloud(["batch", "jobs", "submit", name, f"--location={gcs.REGION}", f"--config={config_path}"])
    print(f"submitted {name}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("submit", "run-seed", "run-sprout", "run-tiles", "collect", "records", "lakes"))
    parser.add_argument("--upload", action="store_true", help="with lakes, copy the list beside the water seed")
    parser.add_argument("kind", nargs="?", choices=("seed", "sprout", "tiles"))
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--work", type=Path, default=Path("/tmp/work"))
    parser.add_argument("--pilot", nargs="?", const="", help="one block, for example 10N_100E; with records, the pilot's")
    parser.add_argument("--pilot-run", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--approved", action="store_true")
    parser.add_argument("--layers", help="the sprouts to write, collect or count, for example dams; by default both")
    args = parser.parse_args()
    layers = args.layers.split(",") if args.layers else None
    for layer in layers or []:
        if layer not in RECIPES:
            parser.error(f"unknown layer {layer}")
    if args.command == "submit":
        if not args.kind:
            parser.error("submit needs seed or sprout")
        command_submit(args.kind, args.pilot or None, args.approved, layers)
    elif args.command == "run-seed":
        run_seed(json.loads(args.plan.read_text()), args.work)
    elif args.command == "run-tiles":
        run_tiles(json.loads(args.plan.read_text()), args.work)
    elif args.command == "run-sprout":
        run_sprout(json.loads(args.plan.read_text()), args.work, args.pilot_run)
    elif args.command == "collect":
        command_collect(layers or list(RECIPES))
    elif args.command == "lakes":
        command_lakes(args.upload)
    else:
        records = seed_records() if args.kind == "seed" else sprout_records(args.pilot is not None)
        print(json.dumps(totals(args.kind or "seed", records.values(), layers or list(RECIPES)), indent=1))


if __name__ == "__main__":
    main()
