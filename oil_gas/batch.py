#!/usr/bin/env python3
"""The global Oil and gas seeds, the `pipelines` and `oil-gas-sites` sprouts and the tiles as Batch jobs in europe-west1.

The 648 blocks of 10° are split into at most 20 runs of similar weight, one Batch task each, as roads, water and mines.
Each block writes its outputs, then its JSON records, so a rerun skips finished blocks. The GEM files and OGIM's used
layers are written on the laptop (python oil_gas/seed.py global --upload) and every seed task reads them.

  python oil_gas/batch.py submit seed --pilot 00N_000E,30N_110W,50N_120W,30N_100W             print the job only
  python oil_gas/batch.py submit seed --pilot 00N_000E,30N_110W,50N_120W,30N_100W --approved  submit it
  python oil_gas/batch.py submit seed --approved                     every block
  python oil_gas/batch.py submit sprout [--pilot ...] --approved     every block, after every seed block has a record
  python oil_gas/batch.py collect                                    the VRTs and STAC files, after every sprout block
  python oil_gas/batch.py submit tiles --pilot 00N_000E,30N_110W [--approved]   those blocks' archive, to scratch
  python oil_gas/batch.py submit tiles --approved                    oil-gas.pmtiles from every seed block
  python oil_gas/batch.py records seed|sprout [--pilot]              totals from the records written so far

A seed block runs the recipes' rules (oil_gas/sprout.py) on the sources and the Energy seed's pipelines in the block
and a margin of MARGIN_M around it, which holds every line a cut, a match or the untagged rule near the block depends
on. It keeps the parts of the lines that lie in the block, so a line crossing a block edge is stored in pieces, once,
and the sites in the block. Each sprout block burns the seed rows of itself and its eight neighbours that reach it.
A seed pilot writes to the seed paths, as the full run would. A sprout pilot writes to the scratch prefix, because its
neighbours' seed blocks may not exist yet. The helpers are roads/batch.py's.

The tiles job is one task on the Tippecanoe image. A seed block holds only what lies in it, so the job reads each seed
block once, writes each layer's features block by block, and runs oil_gas/tiles.py build_archive: one Tippecanoe run a
layer and a tile-join. roads/batch.py publish_vector checks the zooms and uploads; a full run never overwrites the
archive, nor publishes one Tippecanoe extended past the top zoom.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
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

import rules  # noqa: E402  oil_gas/rules.py

ogsprout = _load("oil_gas_sprout", HERE / "sprout.py")
ogseed = _load("oil_gas_seed", HERE / "seed.py")  # SEED (the Energy seed), the source files

TASKS = rb.TASKS
RECIPES = {"pipelines": rules.PIPES, "oil-gas-sites": rules.SITES}
INFRA = {"seed": {"path": ogseed.SEED}}
SOURCES = gcs.gs_join(rules.PIPES["seed"]["path"], "sources/")
DATA = ROOT / "data" / "oil_gas"
CODE_FILES = (
    "oil_gas/batch.py", "oil_gas/rules.py", "oil_gas/sprout.py", "oil_gas/seed.py",
    "roads/batch.py", "roads/blocks.py", "roads/seed.py", "roads/sprout.py", "sprout/cropland.py",
)
RECIPE_COPIES = [f"cookbook/recipes/{r['id']}.json" for r in RECIPES.values()]
TILE_CODE_FILES = tuple(dict.fromkeys((*CODE_FILES, "oil_gas/tiles.py", *rb.TILE_CODE_FILES)))
SHAPES = {
    # The merge holds a block's 100 m pieces of line: Alberta has about 645,000 km of candidates with its margin.
    "seed": {**rb.SHAPES["sprout"], "duckdb_memory": "10GB", "disk_gb": 50},
    # Three 40,000 × 40,000 byte arrays at a time and the COG copy: about 8 GB, plus DuckDB.
    "sprout": {**rb.SHAPES["sprout"]},
    "tiles": {**rb.SHAPES["vector"]},
}
MARGIN_M = 10_000  # three times the furthest a cut reaches (merge_m by rank) and twice untagged_within_m
SPROUT_PADDING = 0.001  # a neighbour's row is read when its bbox comes this close to the block
STAC_DAY = rules.PIPES["sources"]["ogim"]["published"]


def scratch() -> str:
    return "gs://nature-watch-bucket/scratch/oil-gas/"


def seed_object(layer: str, block: str, suffix: str) -> str:
    return rb.seed_object(RECIPES[layer], block, suffix)


def sprout_object(layer: str, block: str, suffix: str, pilot: bool = False) -> str:
    if pilot:
        return gcs.gs_join(scratch(), f"pilot/{layer}/{block}.{suffix}")
    return rb.sprout_object(RECIPES[layer], block, suffix)


# ---- blocks --------------------------------------------------------------------------


def region(block_bounds, margin_m: float = MARGIN_M) -> tuple[float, float, float, float]:
    """The block and margin_m around it, in degrees, clamped to the world. The longitude margin is taken at the
    block's poleward edge, so it is at least margin_m everywhere in it."""
    west, south, east, north = block_bounds
    dlat = margin_m / 111_320
    edge = min(max(abs(south), abs(north)), 85.0)
    dlon = margin_m / (111_320 * math.cos(math.radians(edge)))
    return (max(west - dlon, -180.0), max(south - dlat, -90.0), min(east + dlon, 180.0), min(north + dlat, 90.0))


def in_block_sql(block_bounds, geometry: str = "geometry") -> str:
    """A point in the block's half-open box: west and south edges in, east and north out, but for 180° and 90°."""
    west, south, east, north = block_bounds
    x, y = f"ST_X({geometry})", f"ST_Y({geometry})"
    east_test = f"{x} <= {east}" if east >= 180 else f"{x} < {east}"
    north_test = f"{y} <= {north}" if north >= 90 else f"{y} < {north}"
    return f"{x} >= {west} AND {east_test} AND {y} >= {south} AND {north_test}"


def overlaps(bounds, column: str) -> str:
    west, south, east, north = bounds
    return (f"{column}.xmin <= {east} AND {column}.xmax >= {west} AND {column}.ymin <= {north} "
            f"AND {column}.ymax >= {south}")


def block_sources(files: dict[str, str], osm_paths: list[str], bounds) -> dict[str, str]:
    """Every stem's rows whose bbox meets the bounds, as table expressions for oil_gas/sprout.py."""
    out = {stem: f"(SELECT * FROM read_parquet('{path}') WHERE {overlaps(bounds, 'geometry_bbox')})"
           for stem, path in files.items()}
    if osm_paths:
        listed = "[" + ", ".join(repr(p) for p in osm_paths) + "]"
        out["osm"] = (f"(SELECT * FROM read_parquet({listed}) WHERE subtype = 'utility' AND class = 'pipeline' "
                      f"AND {overlaps(bounds, 'bbox')})")
    return out


# ---- seed task -----------------------------------------------------------------------


def source_files(work: Path) -> dict[str, str]:
    """The uploaded sources, fetched once a task: stem -> local path."""
    out = {}
    names = {**{stem: f"{stem}.parquet" for stem in ogseed.GEM},
             **{layer: f"ogim/{layer}.parquet" for layer in ogseed.global_layers()}}
    for stem, name in names.items():
        local = work / "sources" / name
        local.parent.mkdir(parents=True, exist_ok=True)
        if not local.exists():
            gcs.vsi_copy(gcs.gs_to_vsi(gcs.gs_join(SOURCES, name)), str(local))
        out[stem] = str(local)
    return out


def has_pipelines(record: dict) -> bool:
    """An Energy seed block with utility rows, which may hold pipelines."""
    return bool(record.get("by_subtype", {}).get("utility"))


def osm_blocks(block: str, cache: Path, keep: set[str]) -> list[str]:
    """The Energy seed files of the block and its neighbours that hold utility rows, fetched to the cache."""
    found, _ = rb.neighbour_seeds(INFRA, block, False)
    found = [(n, r) for n, r in found if has_pipelines(r)]
    names = {n for n, _ in found} | keep
    for path in cache.glob("*.parquet"):
        if path.stem not in names:
            path.unlink()
    return [str(rb.fetch_seed(INFRA, n, r, cache)) for n, r in found]


def write_block(con, files: dict[str, str], osm_paths: list[str], block: str, work: Path) -> dict:
    """One block's two seed files in work, and what they hold. A file with no row is removed."""
    started = time.perf_counter()
    bounds = blocks.bounds(block)
    near = region(bounds)
    crs = ogsprout.local_crs(near)
    src = ogsprout.present(con, block_sources(files, osm_paths, near))
    result = {"sources": sorted(src)}
    pipes, sites = work / "pipelines" / f"{block}.parquet", work / "oil-gas-sites" / f"{block}.parquet"
    if any(s in src for s in ("gem_oil", "gem_gas", "osm", "Oil_and_Natural_Gas_Pipelines")):
        result.update(ogsprout.build_pipelines(con, src, near, crs))
        ogsprout.write_pipelines(con, crs, pipes, clip=bounds)
    else:
        pipes.unlink(missing_ok=True)
    result["ogim_lng_replaced"] = ogsprout.build_sites(con, src, crs)
    ogsprout.write_sites(con, sites, in_block_sql(bounds))
    result["seconds"] = round(time.perf_counter() - started, 1)
    result["pipelines"] = describe(con, pipes, "pipelines")
    result["oil-gas-sites"] = describe(con, sites, "oil-gas-sites")
    return result


def describe(con, path: Path, layer: str) -> dict:
    """Rows, bytes and counts of a seed file; the file is removed when it holds no row."""
    if not path.exists():
        return {"rows": 0, "bytes": 0}
    src = f"read_parquet('{path}')"
    rows = con.execute(f"SELECT count(*) FROM {src}").fetchone()[0]
    if not rows:
        path.unlink()
        return {"rows": 0, "bytes": 0}
    out = {"rows": int(rows), "bytes": path.stat().st_size}
    if layer == "pipelines":
        by = con.execute(f"SELECT source || CASE WHEN proposed THEN '/proposed' ELSE '' END, count(*), "
                         f"sum(ST_Length_Spheroid(geometry)) / 1e3, count(since), count(gem_id) FILTER (source <> 'gem') "
                         f"FROM {src} GROUP BY 1 ORDER BY 1").fetchall()
        out.update(by_source={k: int(n) for k, n, *_ in by}, km={k: round(km, 1) for k, _, km, *_ in by},
                   dated=int(sum(d for *_, d, _ in by)), gem_matched=int(sum(g for *_, g in by)))
    else:
        by = con.execute(f"SELECT kind || CASE WHEN proposed THEN '/proposed' ELSE '' END, count(*), count(since) "
                         f"FROM {src} GROUP BY 1 ORDER BY 1").fetchall()
        out.update(by_kind={k: int(n) for k, n, _ in by}, dated=int(sum(d for *_, d in by)))
    return out


def seed_complete(block: str) -> bool:
    """The pipelines record is written last, so with it both seed files of the block are done."""
    return all(rb.is_complete(rb.read_record(seed_object(layer, block, "json")), seed_object(layer, block, "parquet"))
               for layer in ("oil-gas-sites", "pipelines"))


def run_seed(plan: dict, work: Path) -> None:
    rb.require_batch()
    work.mkdir(parents=True, exist_ok=True)
    cache = work / "seed-infra"
    cache.mkdir(parents=True, exist_ok=True)
    con = rb.seedmod.connect(work, SHAPES["seed"]["duckdb_memory"])
    files = source_files(work)
    order = rb.task_blocks(plan)
    for position, block in enumerate(order):
        if seed_complete(block):
            print(f"skip {block}: already written", flush=True)
            continue
        keep = {order[position + 1], *blocks.neighbours(order[position + 1])} if position + 1 < len(order) else set()
        osm_paths = osm_blocks(block, cache, keep)
        result = write_block(con, files, osm_paths, block, work)
        common = {"block": block, "seconds": result["seconds"], "peak_memory_bytes": rb.seedmod.peak_memory_bytes(),
                  "written": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        # The sites record first, the pipelines record last: it marks the block done.
        for layer in ("oil-gas-sites", "pipelines"):
            local = work / layer / f"{block}.parquet"
            if result[layer]["rows"]:
                rb.upload(local, seed_object(layer, block, "parquet"))
                local.unlink()
            record = {**common, **result[layer]}
            if layer == "pipelines":
                record.update({k: result[k] for k in ("sources", "untagged", "untagged_kept", "ogim_lng_replaced")
                               if k in result}, osm_blocks=[Path(p).stem for p in osm_paths])
            rb.write_record(seed_object(layer, block, "json"), record)
        print(json.dumps({**common, "pipelines": result["pipelines"].get("rows"),
                          "sites": result["oil-gas-sites"].get("rows")}), flush=True)


# ---- sprout task ---------------------------------------------------------------------


def sprout_complete(block: str, pilot: bool) -> bool:
    return all(rb.is_complete(rb.read_record(sprout_object(layer, block, "json", pilot)),
                              sprout_object(layer, block, "tif", pilot)) for layer in ("oil-gas-sites", "pipelines"))


def grid_record(block: str) -> dict:
    pixel = rules.PIPES["grid"]["pixel_size_deg"]
    west, north, cols, rows = ogsprout.roads_sprout.snapped(blocks.bounds(block), pixel, tuple(rules.PIPES["grid"]["origin"]))
    return {"width": cols, "height": rows, "transform": [west, pixel, 0, north, 0, -pixel]}


def burn_layer(con, layer: str, paths: list[str], block: str, work: Path, pilot: bool) -> dict:
    """Burn one sprout of a block from its seed paths and upload its COG when a cell is marked."""
    import numpy as np

    bounds = blocks.bounds(block)
    result = {"features": 0, "marked_cells": 0, "dated_cells": 0, "by_value": {}, "bytes": 0}
    if not paths:
        return result
    features = rb.neighbour_filter(paths, bounds, SPROUT_PADDING)
    result["features"] = int(con.execute(f"SELECT count(*) FROM {features} WHERE NOT proposed").fetchone()[0])
    if not result["features"]:
        return result
    burn, cog = ((ogsprout.burn_pipelines, ogsprout.pipelines_cog) if layer == "pipelines"
                 else (ogsprout.burn_sites, ogsprout.sites_cog))
    first, since = burn(con, features, bounds, work)
    marked = int(np.count_nonzero(first))
    if marked:
        result.update(marked_cells=marked, dated_cells=int(np.count_nonzero(since)), by_value=ogsprout.values(first))
        local = work / f"{layer}-{block}.tif"
        result["bytes"] = cog(first, since, bounds, local)
        del first, since
        rb.upload(local, sprout_object(layer, block, "tif", pilot))
        local.unlink()
    return result


def run_sprout(plan: dict, work: Path, pilot: bool) -> None:
    rb.require_batch()
    work.mkdir(parents=True, exist_ok=True)  # DuckDB's home directory
    con = rb.seedmod.connect(work, SHAPES["sprout"]["duckdb_memory"])
    gcs.gdal.SetCacheMax(256 * 1024 * 1024)
    order = rb.task_blocks(plan)
    for position, block in enumerate(order):
        if sprout_complete(block, pilot):
            print(f"skip {block}: already written", flush=True)
            continue
        keep = {order[position + 1], *blocks.neighbours(order[position + 1])} if position + 1 < len(order) else set()
        for layer in ("oil-gas-sites", "pipelines"):  # the pipelines record last: it marks the block done
            started = time.perf_counter()
            cache = work / "seed" / layer
            cache.mkdir(parents=True, exist_ok=True)
            found, missing = rb.neighbour_seeds(RECIPES[layer], block, pilot)
            names = {n for n, _ in found} | keep
            for path in cache.glob("*.parquet"):
                if path.stem not in names:
                    path.unlink()
            paths = [str(rb.fetch_seed(RECIPES[layer], n, r, cache)) for n, r in found]
            fetched = time.perf_counter() - started
            result = burn_layer(con, layer, paths, block, work, pilot)
            record = {"block": block, **result, **grid_record(block),
                      "seed_blocks": [n for n, _ in found], "seed_missing": missing,
                      "fetch_seconds": round(fetched, 1), "seconds": round(time.perf_counter() - started, 1),
                      "peak_memory_bytes": rb.seedmod.peak_memory_bytes(),
                      "written": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            rb.write_record(sprout_object(layer, block, "json", pilot), record)
            print(json.dumps({"layer": layer, **{k: record[k] for k in ("block", "features", "marked_cells", "bytes",
                                                                         "seconds", "peak_memory_bytes")}}), flush=True)


# ---- tiles ---------------------------------------------------------------------------


def tiles_module():
    """oil_gas/tiles.py, which needs tiles/pyramid.py: only the tiles job ships it."""
    return sys.modules.get("oil_gas_tiles") or _load("oil_gas_tiles", HERE / "tiles.py")


def tiles_scratch() -> str:
    return gcs.gs_join(scratch(), "tiles/")


def tiles_plan(pilot: str | None, pipes: dict[str, dict] | None = None, sites: dict[str, dict] | None = None) -> dict:
    """Every block with a row in either seed, or the pilot's blocks. A block needs no neighbours."""
    if pilot:
        names = pilot.split(",")
        for name in names:
            blocks.corner(name)
        return {"kind": "tiles", "blocks": names, "pilot": True}
    pipes = seed_records("pipelines") if pipes is None else pipes
    sites = seed_records("oil-gas-sites") if sites is None else sites
    missing = [b for b in blocks.all_blocks() if b not in pipes or b not in sites]
    if missing:
        raise SystemExit(f"{len(missing)} seed blocks have no record, for example {missing[0]}")
    names = [b for b in blocks.all_blocks() if pipes[b].get("rows") or sites[b].get("rows")]
    return {"kind": "tiles", "blocks": names, "pilot": False}


def tiles_dest(plan: dict) -> str:
    if plan["pilot"]:
        return gcs.gs_join(tiles_scratch(), f"pilot/oil-gas-{'-'.join(plan['blocks'])}.pmtiles")
    return rules.TILES["path"]


def tiles_record(plan: dict) -> str:
    if plan["pilot"]:
        return gcs.gs_join(tiles_scratch(), f"pilot/oil-gas-{'-'.join(plan['blocks'])}.json")
    return gcs.gs_join(tiles_scratch(), "oil-gas-all.json")


def published(path: str) -> bool:
    return gcs.gdal.VSIStatL(gcs.gs_to_vsi(path)) is not None


def run_tiles(plan: dict, work: Path) -> dict:
    """Fetch the plan's seed blocks, build the three-layer archive, then publish it."""
    rb.require_batch()
    otiles = tiles_module()
    import global_cropland as store  # tiles/global_cropland.py: write_json
    started = time.perf_counter()
    work.mkdir(parents=True, exist_ok=True)
    inputs: dict[str, list[str]] = {"pipelines": [], "sites": []}
    for stem, layer in (("pipelines", "pipelines"), ("sites", "oil-gas-sites")):
        cache = work / "seed" / layer
        cache.mkdir(parents=True, exist_ok=True)
        for block in plan["blocks"]:
            record = rb.read_record(seed_object(layer, block, "json"))
            if record and record.get("rows"):
                inputs[stem].append(str(rb.fetch_seed(RECIPES[layer], block, record, cache)))
    fetched = time.perf_counter()
    con = rb.seedmod.connect(work, SHAPES["tiles"]["duckdb_memory"])
    archive = work / "oil-gas.pmtiles"
    built = otiles.build_archive(con, inputs, work / "build", archive)
    published_ = rb.publish_vector(archive, tiles_dest(plan), plan["pilot"], otiles.MIN_ZOOM, otiles.MAX_ZOOM,
                                   exact_max=True)
    result = {**published_, "blocks": len(plan["blocks"]),
              "seed_files": {k: len(v) for k, v in inputs.items()}, **built,
              "fetch_seconds": round(fetched - started, 1),
              "wall_seconds": round(time.perf_counter() - started, 1),
              "peak_memory_bytes": rb.seedmod.peak_memory_bytes(),
              "written": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    store.write_json(tiles_record(plan), result)
    print("tiles " + json.dumps(result), flush=True)
    return result


# ---- collect -------------------------------------------------------------------------


def stac_recipe(layer: str) -> dict:
    """The recipe in the shape roads' VRT and STAC writers read: one `source`, a `period`, and each band's values as
    classes."""
    recipe = RECIPES[layer]
    sources = list(recipe["sources"].values())
    bands = dict(recipe["sprout"]["bands"])
    since = {0: "none dated", **{y - rules.SINCE_OFFSET: str(y) for y in range(rules.FIRST_YEAR + 1, rules.LAST_YEAR + 1)}}
    bands["since"] = since
    return {**recipe, "period": {"start": STAC_DAY, "end": STAC_DAY},
            "source": {"release": "; ".join(f"{s['name']} {s['release']}" for s in sources),
                       "attribution": "; ".join(s["attribution"] for s in sources),
                       "licence": " AND ".join(dict.fromkeys(s["licence"] for s in sources))},
            "sprout": {**recipe["sprout"], "bands": bands}}


def band_names(layer: str) -> tuple[str, str]:
    return tuple(RECIPES[layer]["sprout"]["bands"])


def sprout_records(layer: str, pilot: bool = False) -> dict[str, dict]:
    prefix = gcs.gs_join(scratch(), f"pilot/{layer}/") if pilot else gcs.gs_join(RECIPES[layer]["sprout"]["path"], "blocks/")
    return rb.fetch_records(prefix, DATA / "collect" / f"{'pilot-' if pilot else ''}{layer}-sprout-records")


def seed_records(layer: str = "pipelines") -> dict[str, dict]:
    return rb.fetch_records(RECIPES[layer]["seed"]["path"], DATA / "collect" / f"{layer}-seed-records")


def command_collect() -> None:
    for layer in RECIPES:
        work = DATA / "collect" / "sprout" / layer
        work.mkdir(parents=True, exist_ok=True)
        records = sprout_records(layer)
        missing = [b for b in blocks.all_blocks() if b not in records]
        if missing:
            raise SystemExit(f"{layer}: {len(missing)} sprout blocks have no record, for example {missing[0]}")
        ordered = [records[b] for b in blocks.all_blocks()]
        recipe = stac_recipe(layer)
        names = band_names(layer)
        vrt = work / f"{rb.stem(recipe)}.vrt"
        vrt.write_text(rb.vrt_text(recipe, ordered, names))
        collection, item = rb.stac_documents(recipe, ordered, names)
        (work / "collection.json").write_text(json.dumps(collection, indent=2) + "\n")
        (work / f"{recipe['sprout']['id']}.json").write_text(json.dumps(item, indent=2) + "\n")
        for path in (vrt, work / "collection.json", work / f"{recipe['sprout']['id']}.json"):
            gcs.upload_with_gcloud(path, gcs.gs_join(recipe["sprout"]["path"], path.name))
        print(layer, json.dumps(totals("sprout", ordered)))


def totals(kind: str, records) -> dict:
    records = list(records)
    out: dict = {"blocks": len(records), "with_data": sum(1 for r in records if r.get("bytes"))}
    keys = ("rows", "bytes", "seconds", "dated") if kind == "seed" else (
        "features", "marked_cells", "dated_cells", "bytes", "seconds", "fetch_seconds")
    for key in keys:
        out[key] = round(sum(r.get(key, 0) for r in records), 1)
    for field in ("by_source", "km", "by_kind", "by_value"):
        summed: dict[str, float] = {}
        for r in records:
            for k, v in r.get(field, {}).items():
                summed[k] = round(summed.get(k, 0) + v, 1)
        if summed:
            out[field] = dict(sorted(summed.items(), key=lambda kv: -kv[1]))
    out["peak_memory_bytes_max"] = max((r.get("peak_memory_bytes", 0) for r in records), default=0)
    out["slowest"] = sorted(((r.get("seconds", 0), r["block"]) for r in records), reverse=True)[:3]
    return out


# ---- submit --------------------------------------------------------------------------


def seed_weights(sources: dict[str, dict], infra: dict[str, dict]) -> dict[str, float]:
    """A block's line km and sites (oil_gas/seed.py global), with its neighbours' for the margin, and the Energy
    seed's utility rows it reads with its neighbours. A block with nothing still reads its sources."""
    own = {b: sources.get(b, {}).get("weight", 0.0) for b in blocks.all_blocks()}
    rows = {b: infra.get(b, {}).get("by_subtype", {}).get("utility", 0) for b in blocks.all_blocks()}
    return {b: own[b] + sum(own[n] for n in blocks.neighbours(b)) * 0.05
            + sum(rows[n] for n in [b, *blocks.neighbours(b)]) / 50 + 100 for b in blocks.all_blocks()}


def sprout_weights(pipes: dict[str, dict], sites: dict[str, dict]) -> dict[str, float]:
    """Rows a block reads with its neighbours. A block with any burns ten 1.6 billion-cell passes, however few."""
    rows = {b: pipes.get(b, {}).get("rows", 0) + sites.get(b, {}).get("rows", 0) for b in blocks.all_blocks()}
    weights = {b: sum(rows[n] for n in [b, *blocks.neighbours(b)]) for b in blocks.all_blocks()}
    return {b: (w + 200_000 if w else 0) for b, w in weights.items()}


def make_plan(kind: str, pilot: str | None) -> dict:
    if pilot:
        names = pilot.split(",")
        for name in names:
            blocks.corner(name)
        return {"kind": kind, "groups": [[n] for n in names], "pilot": True}
    if kind == "seed":
        sources = json.loads((DATA / "block-weights.json").read_text())
        infra = rb.fetch_records(INFRA["seed"]["path"], DATA / "collect" / "infra-records")
        return {"kind": kind, "groups": blocks.groups(seed_weights(sources, infra), TASKS, 100.0), "pilot": False}
    pipes, sites = seed_records("pipelines"), seed_records("oil-gas-sites")
    missing = [b for b in blocks.all_blocks() if b not in pipes or b not in sites]
    if missing:
        raise SystemExit(f"{len(missing)} seed blocks have no record, for example {missing[0]}: run the seed job first")
    return {"kind": kind, "groups": blocks.groups(sprout_weights(pipes, sites), TASKS, 20_000.0), "pilot": False}


def batch_job(prefix: str, kind: str, tasks: int, wheel: str, pilot: bool, plan_name: str) -> dict:
    import shards  # tiles/shards.py, on the path roads/batch.py adds

    command = (f"python3 /tmp/in/oil_gas/batch.py run-{kind} --plan /tmp/in/{plan_name} --work /tmp/work"
               + (" --pilot-run" if pilot else ""))
    code = TILE_CODE_FILES if kind == "tiles" else CODE_FILES
    script = shards.bootstrap(prefix, wheel, (*code, *RECIPE_COPIES), plan_name) + command + "\n"
    spec = shards.job_spec(SHAPES[kind], script, tasks, TASKS, gcs.BATCH_ENV)
    if kind == "tiles":
        spec["taskGroups"][0]["taskSpec"]["runnables"][0]["container"]["imageUri"] = rb.VECTOR_IMAGE
    return spec


def job_name(kind: str, pilot: str | None) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
    label = "-pilot" if pilot else ""
    return f"oil-gas-2026-10-{kind}{label}-{stamp}"


def sources_uploaded() -> bool:
    listed = subprocess.run(["gcloud", "storage", "ls", "-r", SOURCES], capture_output=True, text=True).stdout.split()
    return gcs.gs_join(SOURCES, "sources.json") in listed


def command_submit(kind: str, pilot: str | None, approved: bool) -> None:
    if kind == "tiles":
        plan = tiles_plan(pilot)
        if not pilot and published(rules.TILES["path"]):
            raise SystemExit(f"{rules.TILES['path']} exists: not overwritten")
    else:
        plan = make_plan(kind, pilot)
    work = DATA / "batch"
    work.mkdir(parents=True, exist_ok=True)
    wheel = rb.duckdb_wheel(work)
    prefix = scratch()
    name = job_name(kind, pilot)
    plan_name = f"{name}.plan.json"
    tasks = 1 if kind == "tiles" else len(plan["groups"])
    config = batch_job(prefix, kind, tasks, wheel.name, bool(pilot), plan_name)
    (work / "recipe.json").write_text(json.dumps(rules.PIPES, default=str) + "\n")  # the bootstrap fetches one
    copies = []
    for recipe, relative in zip(RECIPES.values(), RECIPE_COPIES):
        copy = work / Path(relative).name
        copy.write_text(json.dumps(recipe, default=str) + "\n")
        copies.append((copy, relative))
    (work / plan_name).write_text(json.dumps(plan) + "\n")
    config_path = work / f"{name}.json"
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    if kind == "tiles":
        print(f"job {name}: 1 task, {len(plan['blocks'])} blocks, spot {SHAPES[kind]['machine']}, image {rb.VECTOR_IMAGE}")
    else:
        sizes = [len(g) for g in plan["groups"]]
        print(f"job {name}: {len(sizes)} task(s), {sum(sizes)} blocks, {min(sizes)}–{max(sizes)} a task, "
              f"spot {SHAPES[kind]['machine']}")
    print(f"config {config_path}")
    print(f"status: gcloud batch jobs describe {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"tasks:  gcloud batch tasks list --job={name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"cancel: gcloud batch jobs delete {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    if kind == "seed":
        print(f"output: {rules.PIPES['seed']['path']} and {rules.SITES['seed']['path']}")
    elif kind == "tiles":
        print(f"output: {tiles_dest(plan)}")
    else:
        print("output: " + (gcs.gs_join(scratch(), "pilot/") if pilot else
                            " and ".join(gcs.gs_join(r["sprout"]["path"], "blocks/") for r in RECIPES.values())))
    if not approved:
        print("not submitted: pass --approved once the cost is approved")
        return
    if kind == "seed" and not sources_uploaded():
        raise SystemExit(f"no sources at {SOURCES}: run python oil_gas/seed.py global --upload")
    for relative in TILE_CODE_FILES if kind == "tiles" else CODE_FILES:
        gcs.upload_with_gcloud(ROOT / relative, prefix + "code/" + relative)
    for copy, relative in copies:
        gcs.upload_with_gcloud(copy, prefix + "code/" + relative)
    for path in (work / "recipe.json", work / plan_name, wheel):
        gcs.upload_with_gcloud(path, prefix + "code/" + path.name)
    gcs.gcloud(["services", "enable", "batch.googleapis.com"])
    gcs.gcloud(["batch", "jobs", "submit", name, f"--location={gcs.REGION}", f"--config={config_path}"])
    print(f"submitted {name}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("submit", "run-seed", "run-sprout", "run-tiles", "collect", "records"))
    parser.add_argument("kind", nargs="?", choices=("seed", "sprout", "tiles"))
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--work", type=Path, default=Path("/tmp/work"))
    parser.add_argument("--pilot", nargs="?", const="", help="blocks, for example 00N_000E,30N_110W; with records, the pilot's")
    parser.add_argument("--pilot-run", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--approved", action="store_true")
    args = parser.parse_args()
    if args.command == "submit":
        if not args.kind:
            parser.error("submit needs seed, sprout or tiles")
        command_submit(args.kind, args.pilot or None, args.approved)
    elif args.command == "run-seed":
        run_seed(json.loads(args.plan.read_text()), args.work)
    elif args.command == "run-sprout":
        run_sprout(json.loads(args.plan.read_text()), args.work, args.pilot_run)
    elif args.command == "run-tiles":
        run_tiles(json.loads(args.plan.read_text()), args.work)
    elif args.command == "collect":
        command_collect()
    else:
        kind = args.kind or "seed"
        for layer in RECIPES:
            records = seed_records(layer) if kind == "seed" else sprout_records(layer, args.pilot is not None)
            print(layer, json.dumps(totals(kind, records.values()), indent=1))


if __name__ == "__main__":
    main()
