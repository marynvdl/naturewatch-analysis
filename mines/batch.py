#!/usr/bin/env python3
"""The global Mines seed and the `mines` sprout as Batch jobs in europe-west1.

The 648 blocks of 10° are split into at most 20 runs of similar weight, one Batch task each, as roads, energy and
water. Each block writes its output, then a JSON record, so a rerun skips finished blocks. Tang and Xu are written
whole on the laptop (python mines/seed.py satellite --upload) and every seed task reads them.

  python mines/batch.py submit seed --pilot 20S_020E,30S_020E             print the pilot job, submit nothing
  python mines/batch.py submit seed --pilot 20S_020E,30S_020E --approved  submit it
  python mines/batch.py submit seed --approved                            every block
  python mines/batch.py submit sprout [--pilot ...] --approved            every block, after every seed block has a record
  python mines/batch.py collect                                           the VRT and STAC files, after every sprout block
  python mines/batch.py records seed|sprout [--pilot]                     totals from the records written so far
  python mines/batch.py submit tiles --pilot 20S_020E,30S_020E [--approved]  those blocks' archive, to scratch
  python mines/batch.py submit tiles --approved                           mines.pmtiles: every seed block, one Tippecanoe run

A seed block holds the Overture quarry and landfill polygons and the Tang and Xu polygons whose bbox centre is in it.
Each Tang and OpenStreetMap row takes the earliest year of the Xu polygons it meets, from the whole Xu file. A sprout
block burns the seed rows of itself and its eight neighbours that meet it. A seed pilot writes to the seed path, as the
full run would. A sprout pilot writes to the scratch prefix, because its neighbours' seed blocks may not exist yet.
The tiles job is one task on the Tippecanoe image: each seed row's three features (mines/tiles.py), written once from
its own block, then one archive, published with roads/batch.py's publish_vector.
The helpers are roads/batch.py's and water/batch.py's.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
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

import rules  # noqa: E402  mines/rules.py

msprout = _load("mines_sprout", HERE / "sprout.py")
wseed = _load("water_seed", ROOT / "water" / "seed.py")  # WINDOW_SELECT, bbox_where, THEMES

RECIPE = rules.RECIPE
TASKS = rb.TASKS
RELEASE = RECIPE["sources"]["overture"]["release"]
SOURCE = {"path": wseed.THEMES["land_use"].replace(wseed.RELEASE, RELEASE), "s3_region": "us-west-2", "release": RELEASE}
SATELLITE = gcs.gs_join(RECIPE["seed"]["path"], "sources/")
SATELLITE_PARTS = ("tang", "xu")
DATA = ROOT / "data" / "mines"
CODE_FILES = (
    "mines/batch.py", "mines/rules.py", "mines/sprout.py", "water/seed.py",
    "roads/batch.py", "roads/blocks.py", "roads/seed.py", "roads/sprout.py", "sprout/cropland.py",
)
RECIPE_COPY = f"cookbook/recipes/{RECIPE['id']}.json"  # rules.py reads it on Batch
TILE_CODE_FILES = (*CODE_FILES, "mines/tiles.py", *rb.TILE_CODE_FILES)
SHAPES = {
    "seed": {**rb.SHAPES["seed"]},
    # Two 40,000 × 40,000 byte bands, a pass array and the COG copy: about 8 GB, plus DuckDB.
    "sprout": {**rb.SHAPES["sprout"]},
    "tiles": {**rb.SHAPES["vector"]},
}
SPROUT_PADDING = 0.001  # a neighbour's row is read when its bbox comes this close to the block


def scratch() -> str:
    return "gs://nature-watch-bucket/scratch/mines/"


def sprout_object(block: str, suffix: str, pilot: bool = False) -> str:
    if pilot:
        return gcs.gs_join(scratch(), f"pilot/{block}.{suffix}")
    return rb.sprout_object(RECIPE, block, suffix)


# ---- seed task -----------------------------------------------------------------------


def fetch_satellite(work: Path) -> dict[str, str]:
    out = {}
    for part in SATELLITE_PARTS:
        local = work / "satellite" / f"{part}.parquet"
        local.parent.mkdir(parents=True, exist_ok=True)
        if not local.exists():
            gcs.vsi_copy(gcs.gs_to_vsi(gcs.gs_join(SATELLITE, f"{part}.parquet")), str(local))
        out[part] = f"read_parquet('{local}')"
    return out


def block_query(landuse: str, satellite: dict[str, str], block_bounds) -> str:
    """One block's seed rows: those whose bbox centre is in it, dated against every Xu polygon."""
    centre, order = rb.seedmod.centre_filter(block_bounds)
    near = wseed.bbox_where(block_bounds)
    kept = f"class IN ({', '.join(repr(c) for c in rules.OSM_CLASSES)})"
    rows = msprout.features_query(
        f"(SELECT * FROM {satellite['tang']} WHERE {centre})",
        f"(SELECT * FROM {satellite['xu']} WHERE {centre})",
        f"({wseed.WINDOW_SELECT} FROM {landuse} WHERE {near} AND {centre} AND {kept})",
        xu_all=satellite["xu"],
    )
    return f"SELECT * FROM ({rows}) ORDER BY {order.replace(', id', ', source, source_id')}"


def write_block(con, landuse: str, satellite: dict[str, str], block_bounds, dest: Path) -> dict:
    """One block's seed at dest, and its rows by source and kind. No file when there is no row."""
    started = time.perf_counter()
    dest.parent.mkdir(parents=True, exist_ok=True)
    con.execute(f"COPY ({block_query(landuse, satellite, block_bounds)}) TO '{dest}' (FORMAT parquet, COMPRESSION zstd)")
    seconds = time.perf_counter() - started
    counts = con.execute(
        f"SELECT source || '/' || kind, count(*), count(since) FROM read_parquet('{dest}') GROUP BY 1 ORDER BY 1"
    ).fetchall()
    rows = int(sum(n for _, n, _ in counts))
    stored = dest.stat().st_size
    if rows == 0:
        dest.unlink()
        stored = 0
    return {"rows": rows, "bytes": stored, "seconds": round(seconds, 1),
            "by_kind": {k: int(n) for k, n, _ in counts}, "dated": int(sum(d for _, _, d in counts))}


def run_seed(plan: dict, work: Path) -> None:
    rb.require_batch()
    work.mkdir(parents=True, exist_ok=True)
    con = rb.seedmod.connect(work, SHAPES["seed"]["duckdb_memory"])
    con.execute(f"SET s3_region='{SOURCE['s3_region']}'")
    satellite = fetch_satellite(work)
    landuse = f"read_parquet('{SOURCE['path']}')"
    for block in rb.task_blocks(plan):
        data, record_path = rb.seed_object(RECIPE, block, "parquet"), rb.seed_object(RECIPE, block, "json")
        if rb.is_complete(rb.read_record(record_path), data):
            print(f"skip {block}: already written", flush=True)
            continue
        local = work / f"{block}.parquet"
        result = write_block(con, landuse, satellite, blocks.bounds(block), local)
        if result["rows"]:
            rb.upload(local, data)
            local.unlink()
        record = {"block": block, "release": RELEASE, **result, "peak_memory_bytes": rb.seedmod.peak_memory_bytes(),
                  "written": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        rb.write_record(record_path, record)
        print(json.dumps(record), flush=True)


# ---- sprout task ---------------------------------------------------------------------


def neighbour_filter(paths: list[str], bounds) -> str:
    """The seed rows of the block and its neighbours that may reach it."""
    files = "[" + ", ".join(repr(p) for p in paths) + "]"
    west, south, east, north = bounds
    pad = SPROUT_PADDING
    return (f"(SELECT * FROM read_parquet({files}) WHERE bbox.xmin <= {east + pad} AND bbox.xmax >= {west - pad} "
            f"AND bbox.ymin <= {north + pad} AND bbox.ymax >= {south - pad})")


def sprout_complete(record: dict | None, block: str, pilot: bool) -> bool:
    return rb.is_complete(record, sprout_object(block, "tif", pilot))


def run_sprout(plan: dict, work: Path, pilot: bool) -> None:
    import numpy as np

    rb.require_batch()
    cache = work / "seed"
    cache.mkdir(parents=True, exist_ok=True)
    con = rb.seedmod.connect(work, SHAPES["sprout"]["duckdb_memory"])
    gcs.gdal.SetCacheMax(256 * 1024 * 1024)
    order = rb.task_blocks(plan)
    for position, block in enumerate(order):
        record_path = sprout_object(block, "json", pilot)
        if sprout_complete(rb.read_record(record_path), block, pilot):
            print(f"skip {block}: already written", flush=True)
            continue
        started = time.perf_counter()
        found, missing = rb.neighbour_seeds(RECIPE, block, pilot)
        keep = {order[position + 1], *blocks.neighbours(order[position + 1])} if position + 1 < len(order) else set()
        names = {n for n, _ in found} | keep
        for path in cache.glob("*.parquet"):
            if path.stem not in names:
                path.unlink()
        paths = [str(rb.fetch_seed(RECIPE, n, r, cache)) for n, r in found]
        fetched = time.perf_counter() - started
        bounds = blocks.bounds(block)
        result = {"features": 0, "marked_cells": 0, "dated_cells": 0, "by_value": {}, "bytes": 0}
        if paths:
            features = neighbour_filter(paths, bounds)
            result["features"] = int(con.execute(f"SELECT count(*) FROM {features}").fetchone()[0])
        if result["features"]:
            sources, since = msprout.burn_features(con, features, bounds, work)
            marked = int(np.count_nonzero(sources))
            if marked:
                values, counts = np.unique(sources, return_counts=True)
                result.update(marked_cells=marked, dated_cells=int(np.count_nonzero(since)),
                              by_value={str(int(v)): int(c) for v, c in zip(values, counts) if v})
                local = work / f"{block}.tif"
                result["bytes"] = msprout.write_cog(sources, since, bounds, local)
                del sources, since
                rb.upload(local, sprout_object(block, "tif", pilot))
                local.unlink()
        pixel = RECIPE["grid"]["pixel_size_deg"]
        west, north, cols, rows = msprout.roads_sprout.snapped(bounds, pixel, tuple(RECIPE["grid"]["origin"]))
        record = {
            "block": block, **result, "width": cols, "height": rows, "transform": [west, pixel, 0, north, 0, -pixel],
            "seed_blocks": [n for n, _ in found], "seed_missing": missing,
            "fetch_seconds": round(fetched, 1), "seconds": round(time.perf_counter() - started, 1),
            "peak_memory_bytes": rb.seedmod.peak_memory_bytes(),
            "written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        rb.write_record(record_path, record)
        print(json.dumps(record), flush=True)


# ---- tiles ---------------------------------------------------------------------------


def tiles_module():
    """mines/tiles.py, which needs tiles/pyramid.py: only the tiles job ships it."""
    return sys.modules.get("mines_tiles") or _load("mines_tiles", HERE / "tiles.py")


def tiles_scratch() -> str:
    return gcs.gs_join(scratch(), "tiles/")


def tiles_plan(pilot: str | None, seeds: dict[str, dict] | None = None) -> dict:
    """Every seed block with rows, or the pilot's blocks."""
    if pilot:
        names = pilot.split(",")
        for name in names:
            blocks.corner(name)
        return {"kind": "tiles", "blocks": names, "pilot": True}
    seeds = seed_records() if seeds is None else seeds
    missing = [b for b in blocks.all_blocks() if b not in seeds]
    if missing:
        raise SystemExit(f"{len(missing)} seed blocks have no record, for example {missing[0]}")
    return {"kind": "tiles", "blocks": [b for b in blocks.all_blocks() if seeds[b].get("rows")], "pilot": False}


def tiles_dest(plan: dict) -> str:
    if plan["pilot"]:
        return gcs.gs_join(tiles_scratch(), f"pilot/mines-{'-'.join(plan['blocks'])}.pmtiles")
    return RECIPE["tiles"]["path"]


def tiles_record(plan: dict) -> str:
    return gcs.gs_join(tiles_scratch(), f"pilot/mines-{'-'.join(plan['blocks'])}.json" if plan["pilot"] else "mines-all.json")


def read_blocks(plan: dict) -> list[str]:
    """The seed blocks to read: the plan's blocks, and for a pilot their neighbours, so every cluster of a pilot block
    is whole."""
    if not plan["pilot"]:
        return plan["blocks"]
    return list(dict.fromkeys(n for b in plan["blocks"] for n in [b, *blocks.neighbours(b)]))


def write_features(con, mtiles, paths: list[str], only: set[str] | None, handle) -> dict:
    """Cluster every row of these seed files at once, then write the merged features of the clusters whose home block
    is in `only` (every home without it), block by block. Returns the counts."""
    files = "[" + ", ".join(repr(p) for p in paths) + "]"
    started = time.perf_counter()
    rows = mtiles.load(con, f"read_parquet({files})")
    homes = mtiles.cluster(con)
    clustered = time.perf_counter()
    totals = {"rows": rows, "features": 0, "footprints": 0, "clusters": 0, "parts": 0, "footprint_km2": 0.0,
              "merged_km2": 0.0, "home_blocks": 0, "cluster_seconds": round(clustered - started, 1)}
    for block in blocks.all_blocks():
        if block not in homes or (only is not None and block not in only):
            continue
        for feature in mtiles.merged_features(con, homes[block]):
            handle.write(json.dumps(feature) + "\n")
            totals["features"] += 1
        found = mtiles.counts(con)
        for key in ("footprints", "clusters", "parts", "footprint_km2", "merged_km2"):
            totals[key] = round(totals[key] + found[key], 1)
        totals["home_blocks"] += 1
        print(f"{block}: {found}, {totals['features']} features so far", flush=True)
    return totals


def run_tiles(plan: dict, work: Path) -> dict:
    """Merge the footprints of the plan's blocks, write their features, one Tippecanoe archive, then publish it."""
    import subprocess

    rb.require_batch()
    mtiles = tiles_module()
    import global_cropland as store  # tiles/global_cropland.py: write_json
    started = time.perf_counter()
    cache = work / "seed"
    cache.mkdir(parents=True, exist_ok=True)
    paths = []
    for block in read_blocks(plan):
        record = rb.read_record(rb.seed_object(RECIPE, block, "json"))
        if record and record.get("rows"):
            paths.append(str(rb.fetch_seed(RECIPE, block, record, cache)))
    fetched = time.perf_counter()
    con = rb.seedmod.connect(work, SHAPES["tiles"]["duckdb_memory"])
    geojson = work / "mines.geojsons"
    with geojson.open("w") as handle:
        counts = write_features(con, mtiles, paths, set(plan["blocks"]) if plan["pilot"] else None, handle)
    read = time.perf_counter()
    archive = work / "mines.pmtiles"
    subprocess.run(mtiles.tippecanoe_args(geojson, archive), check=True)
    built = time.perf_counter()
    published = rb.publish_vector(archive, tiles_dest(plan), plan["pilot"], mtiles.MIN_ZOOM, mtiles.MAX_ZOOM, exact_max=True)
    result = {
        **published, "blocks_read": len(paths), **counts,
        "fetch_seconds": round(fetched - started, 1), "merge_seconds": round(read - fetched, 1),
        "tippecanoe_seconds": round(built - read, 1),
        "wall_seconds": round(time.perf_counter() - started, 1), "peak_memory_bytes": rb.seedmod.peak_memory_bytes(),
        "written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    store.write_json(tiles_record(plan), result)
    print("tiles " + json.dumps(result), flush=True)
    return result


# ---- collect -------------------------------------------------------------------------


def stac_recipe() -> dict:
    """The recipe in the shape roads' VRT and STAC writers read: one `source`, and each band's values as classes."""
    sources = list(RECIPE["sources"].values())
    since = {0: "none dated", **{y - rules.SINCE_OFFSET: str(y) for _, y in rules.PERIODS}}
    return {**RECIPE,
            "source": {"release": "; ".join(f"{s['name']} {s['release']}" for s in sources),
                       "attribution": "; ".join(s["attribution"] for s in sources),
                       "licence": " AND ".join(dict.fromkeys(s["licence"] for s in sources))},
            "sprout": {**RECIPE["sprout"], "bands": {"sources": RECIPE["sprout"]["bands"]["sources"], "since": since}}}


def sprout_records(pilot: bool = False) -> dict[str, dict]:
    prefix = gcs.gs_join(scratch(), "pilot/") if pilot else gcs.gs_join(RECIPE["sprout"]["path"], "blocks/")
    return rb.fetch_records(prefix, DATA / "collect" / ("pilot-records" if pilot else "sprout-records"))


def command_collect() -> None:
    work = DATA / "collect" / "sprout"
    work.mkdir(parents=True, exist_ok=True)
    records = sprout_records()
    missing = [b for b in blocks.all_blocks() if b not in records]
    if missing:
        raise SystemExit(f"{len(missing)} sprout blocks have no record, for example {missing[0]}")
    ordered = [records[b] for b in blocks.all_blocks()]
    recipe = stac_recipe()
    vrt = work / f"{rb.stem(recipe)}.vrt"
    vrt.write_text(rb.vrt_text(recipe, ordered, ("sources", "since")))
    collection, item = rb.stac_documents(recipe, ordered, ("sources", "since"))
    (work / "collection.json").write_text(json.dumps(collection, indent=2) + "\n")
    (work / f"{recipe['sprout']['id']}.json").write_text(json.dumps(item, indent=2) + "\n")
    for path in (vrt, work / "collection.json", work / f"{recipe['sprout']['id']}.json"):
        gcs.upload_with_gcloud(path, gcs.gs_join(recipe["sprout"]["path"], path.name))
    print(json.dumps(totals("sprout", ordered)))


def totals(kind: str, records) -> dict:
    records = list(records)
    out: dict = {"blocks": len(records)}
    keys = ("rows", "bytes", "seconds", "dated") if kind == "seed" else (
        "features", "marked_cells", "dated_cells", "bytes", "seconds", "fetch_seconds")
    out["with_data"] = sum(1 for r in records if r.get("bytes"))
    for key in keys:
        out[key] = round(sum(r.get(key, 0) for r in records), 1)
    field = "by_kind" if kind == "seed" else "by_value"
    summed: dict[str, int] = {}
    for r in records:
        for k, v in r.get(field, {}).items():
            summed[k] = summed.get(k, 0) + v
    out[field] = dict(sorted(summed.items(), key=lambda kv: -kv[1]))
    out["peak_memory_bytes_max"] = max((r.get("peak_memory_bytes", 0) for r in records), default=0)
    return out


# ---- submit --------------------------------------------------------------------------


def seed_records() -> dict[str, dict]:
    return rb.fetch_records(RECIPE["seed"]["path"], DATA / "collect" / "seed-records")


def sprout_weights(seeds: dict[str, dict]) -> dict[str, float]:
    """Rows a block reads with its neighbours. A block with any burns seven 1.6 billion-cell passes, however few."""
    rows = {b: seeds.get(b, {}).get("rows", 0) for b in blocks.all_blocks()}
    weights = {b: sum(rows[n] for n in [b, *blocks.neighbours(b)]) for b in blocks.all_blocks()}
    return {b: (w + 200_000 if w else 0) for b, w in weights.items()}


def make_plan(kind: str, pilot: str | None) -> dict:
    if pilot:
        names = pilot.split(",")
        for name in names:
            blocks.corner(name)
        return {"kind": kind, "groups": [[n] for n in names], "pilot": True}
    if kind == "seed":
        weights = blocks.footer_weights(json.loads((DATA / "footers-land-use.json").read_text()))
    else:
        seeds = seed_records()
        missing = [b for b in blocks.all_blocks() if b not in seeds]
        if missing:
            raise SystemExit(f"{len(missing)} seed blocks have no record, for example {missing[0]}: run the seed job first")
        weights = sprout_weights(seeds)
    return {"kind": kind, "groups": blocks.groups(weights, TASKS, 20_000.0), "pilot": False}


def batch_job(prefix: str, kind: str, tasks: int, wheel: str, pilot: bool, plan_name: str) -> dict:
    import shards  # tiles/shards.py, on the path roads/batch.py adds

    command = (f"python3 /tmp/in/mines/batch.py run-{kind} --plan /tmp/in/{plan_name} --work /tmp/work"
               + (" --pilot-run" if pilot else ""))
    code = TILE_CODE_FILES if kind == "tiles" else CODE_FILES
    script = shards.bootstrap(prefix, wheel, (*dict.fromkeys(code), RECIPE_COPY), plan_name) + command + "\n"
    spec = shards.job_spec(SHAPES[kind], script, tasks, TASKS, gcs.BATCH_ENV)
    if kind == "tiles":
        spec["taskGroups"][0]["taskSpec"]["runnables"][0]["container"]["imageUri"] = rb.VECTOR_IMAGE
    return spec


def job_name(kind: str, pilot: str | None) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
    label = f"-pilot-{pilot.lower().replace('_', '-').replace(',', '-')}" if pilot else ""
    return f"mines-2026-10-{kind}{label}-{stamp}"


def satellite_uploaded() -> bool:
    import subprocess

    listed = subprocess.run(["gcloud", "storage", "ls", SATELLITE], capture_output=True, text=True).stdout.split()
    return all(gcs.gs_join(SATELLITE, f"{p}.parquet") in listed for p in SATELLITE_PARTS)


def published(path: str) -> bool:
    import subprocess

    return subprocess.run(["gcloud", "storage", "ls", path], capture_output=True, text=True).returncode == 0


def command_submit(kind: str, pilot: str | None, approved: bool) -> None:
    if kind == "tiles":
        plan = tiles_plan(pilot)
        if not pilot and published(RECIPE["tiles"]["path"]):
            raise SystemExit(f"{RECIPE['tiles']['path']} exists: not overwritten")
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
    (work / "recipe.json").write_text(json.dumps(RECIPE, default=str) + "\n")  # the bootstrap fetches one
    copy = work / Path(RECIPE_COPY).name
    copy.write_text(json.dumps(RECIPE, default=str) + "\n")
    (work / plan_name).write_text(json.dumps(plan) + "\n")
    config_path = work / f"{name}.json"
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    if kind == "tiles":
        print(f"job {name}: 1 task, {len(plan['blocks'])} blocks, spot {SHAPES[kind]['machine']}, image {rb.VECTOR_IMAGE}")
    else:
        sizes = [len(g) for g in plan["groups"]]
        print(f"job {name}: {len(sizes)} task(s), {sum(sizes)} blocks, {min(sizes)}–{max(sizes)} a task, spot {SHAPES[kind]['machine']}")
    print(f"config {config_path}")
    print(f"status: gcloud batch jobs describe {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"tasks:  gcloud batch tasks list --job={name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"cancel: gcloud batch jobs delete {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    if kind == "seed":
        print(f"output: {RECIPE['seed']['path']}")
    elif kind == "tiles":
        print(f"output: {tiles_dest(plan)}")
    else:
        print(f"output: {gcs.gs_join(scratch(), 'pilot/') if pilot else gcs.gs_join(RECIPE['sprout']['path'], 'blocks/')}")
    if not approved:
        print("not submitted: pass --approved once the cost is approved")
        return
    if kind == "seed" and not satellite_uploaded():
        raise SystemExit(f"no Tang or Xu at {SATELLITE}: run python mines/seed.py satellite --upload")
    for relative in dict.fromkeys(TILE_CODE_FILES if kind == "tiles" else CODE_FILES):
        gcs.upload_with_gcloud(ROOT / relative, prefix + "code/" + relative)
    gcs.upload_with_gcloud(copy, prefix + "code/" + RECIPE_COPY)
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
    parser.add_argument("--pilot", nargs="?", const="", help="blocks, for example 20S_020E,30S_020E; with records, the pilot's")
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
        records = seed_records() if args.kind == "seed" else sprout_records(args.pilot is not None)
        print(json.dumps(totals(args.kind or "seed", records.values()), indent=1))


if __name__ == "__main__":
    main()
