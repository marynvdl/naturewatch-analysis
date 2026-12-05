#!/usr/bin/env python3
"""The global railways seed, sprout and tiles as Batch jobs in europe-west1.

The 648 blocks of 10° are split into at most 20 runs of similar weight, one Batch task each, as roads.
Each block writes its output, then a JSON record, so a rerun skips finished blocks.

  python railways/batch.py submit seed --pilot 30S_020E,50N_010E             print the pilot job, submit nothing
  python railways/batch.py submit seed --pilot 30S_020E,50N_010E --approved  submit it, one task a block
  python railways/batch.py submit sprout --pilot 30S_020E,50N_010E --approved
  python railways/batch.py submit seed --approved                            every block
  python railways/batch.py submit sprout --approved                          every block, after every seed block has a record
  python railways/batch.py collect                                           the VRT and STAC files, after every sprout block
  python railways/batch.py records seed|sprout [--pilot]                     totals from the records written so far
  python railways/batch.py submit tiles --pilot 5-18-18,5-17-10 [--approved] some shards
  python railways/batch.py submit tiles --approved                           every shard
  python railways/batch.py submit merge --approved                           after every shard has a record: merge, verify, publish

The archive is the roads shard and merge flow (tiles/shards.py) with the railways encoding (railways/tiles.py).
A pilot shard writes where the full run would, so the full run skips it.

A seed pilot writes to the seed path, as the full run would. A sprout pilot writes to the scratch prefix,
because its neighbours' seed blocks may not exist yet. The helpers are roads/batch.py's.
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

import rules  # noqa: E402

rseed = _load("railways_seed", HERE / "seed.py")
rsprout = _load("railways_sprout", HERE / "sprout.py")

RECIPE = rules.RECIPE
TASKS = rb.TASKS
BANDS = ("status",)
DATA = ROOT / "data" / "railways"
CODE_FILES = (
    "railways/batch.py", "railways/rules.py", "railways/seed.py", "railways/sprout.py",
    "roads/batch.py", "roads/blocks.py", "roads/seed.py", "roads/sprout.py", "sprout/cropland.py",
)
RECIPE_COPY = f"cookbook/recipes/{RECIPE['id']}.json"
SHAPES = {
    "seed": {**rb.SHAPES["seed"]},
    # One 40,000 × 40,000 byte band, 1.6 GB, plus the pieces of the block and its neighbours.
    "sprout": {**rb.SHAPES["sprout"]},
    "tiles": {**rb.SHAPES["tiles"]},
    "merge": {**rb.SHAPES["merge"]},
}
TILE_CODE_FILES = (*rb.TILE_CODE_FILES, "railways/rules.py", "railways/tiles.py", "sprout/cropland.py")


def scratch() -> str:
    return f"gs://nature-watch-bucket/scratch/railways/{RECIPE['id']}/"


def seed_object(block: str, suffix: str) -> str:
    return rb.seed_object(RECIPE, block, suffix)


def sprout_object(block: str, suffix: str, pilot: bool = False) -> str:
    if pilot:
        return gcs.gs_join(scratch(), f"pilot/{block}.{suffix}")
    return rb.sprout_object(RECIPE, block, suffix)


def connect(work: Path, memory: str):
    con = rb.seedmod.connect(work, memory)
    con.execute("SET geometry_always_xy = true")
    return con


# ---- seed task -----------------------------------------------------------------------


def run_seed(plan: dict, work: Path) -> None:
    rb.require_batch()
    work.mkdir(parents=True, exist_ok=True)
    con = connect(work, SHAPES["seed"]["duckdb_memory"])
    con.execute(f"SET s3_region='{RECIPE['source']['s3_region']}'")
    source = f"read_parquet('{RECIPE['source']['path']}')"
    for block in rb.task_blocks(plan):
        data, record_path = seed_object(block, "parquet"), seed_object(block, "json")
        if rb.is_complete(rb.read_record(record_path), data):
            print(f"skip {block}: already written", flush=True)
            continue
        local = work / f"{block}.parquet"
        result = rseed.write_block(con, source, blocks.bounds(block), local)
        if result["rows"]:
            rb.upload(local, data)
            local.unlink()
        record = {
            "block": block, "release": RECIPE["source"]["release"], **result,
            "peak_memory_bytes": rb.seedmod.peak_memory_bytes(),
            "written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        rb.write_record(record_path, record)
        print(json.dumps(record), flush=True)


# ---- sprout task ---------------------------------------------------------------------


def run_sprout(plan: dict, work: Path, pilot: bool) -> None:
    rb.require_batch()
    cache = work / "seed"
    cache.mkdir(parents=True, exist_ok=True)
    con = connect(work, SHAPES["sprout"]["duckdb_memory"])
    gcs.gdal.SetCacheMax(256 * 1024 * 1024)
    order = rb.task_blocks(plan)
    for position, block in enumerate(order):
        record_path = sprout_object(block, "json", pilot)
        if rb.is_complete(rb.read_record(record_path), sprout_object(block, "tif", pilot)):
            print(f"skip {block}: already written", flush=True)
            continue
        started = time.perf_counter()
        found, missing = rb.neighbour_seeds(RECIPE, block, pilot)
        keep = {name for name, _ in found}
        if position + 1 < len(order):
            keep |= {order[position + 1], *blocks.neighbours(order[position + 1])}
        for path in cache.glob("*.parquet"):
            if path.stem not in keep:
                path.unlink()
        paths = [str(rb.fetch_seed(RECIPE, name, r, cache)) for name, r in found]
        fetched = time.perf_counter() - started
        bounds = blocks.bounds(block)
        burned = {"segments": 0, "pieces": 0, "marked_cells": 0, "by_value": {}, "bytes": 0}
        if paths:
            burned = rsprout.burn_block(con, paths, bounds, work, lambda local: rb.upload(local, sprout_object(block, "tif", pilot)))
        pixel = RECIPE["grid"]["pixel_size_deg"]
        west, north, cols, rows = rsprout.roads_sprout.snapped(bounds, pixel, tuple(RECIPE["grid"]["origin"]))
        record = {
            "block": block, **burned, "width": cols, "height": rows, "transform": [west, pixel, 0, north, 0, -pixel],
            "seed_blocks": [name for name, _ in found], "seed_missing": missing,
            "fetch_seconds": round(fetched, 1), "seconds": round(time.perf_counter() - started, 1),
            "peak_memory_bytes": rb.seedmod.peak_memory_bytes(),
            "written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        rb.write_record(record_path, record)
        print(json.dumps(record), flush=True)


# ---- collect and records -------------------------------------------------------------


def seed_records() -> dict[str, dict]:
    return rb.fetch_records(RECIPE["seed"]["path"], DATA / "collect" / "seed-records")


def sprout_records(pilot: bool = False) -> dict[str, dict]:
    prefix = gcs.gs_join(scratch(), "pilot/") if pilot else gcs.gs_join(RECIPE["sprout"]["path"], "blocks/")
    return rb.fetch_records(prefix, DATA / "collect" / "sprout-records")


def command_collect() -> None:
    work = DATA / "collect"
    records = sprout_records()
    missing = [b for b in blocks.all_blocks() if b not in records]
    if missing:
        raise SystemExit(f"{len(missing)} sprout blocks have no record, for example {missing[0]}")
    ordered = [records[b] for b in blocks.all_blocks()]
    out = work / "collection"
    out.mkdir(parents=True, exist_ok=True)
    vrt = out / f"{rb.stem(RECIPE)}.vrt"
    vrt.write_text(rb.vrt_text(RECIPE, ordered, BANDS))
    collection, item = rb.stac_documents(RECIPE, ordered, BANDS)
    (out / "collection.json").write_text(json.dumps(collection, indent=2) + "\n")
    (out / f"{RECIPE['sprout']['id']}.json").write_text(json.dumps(item, indent=2) + "\n")
    for path in (vrt, out / "collection.json", out / f"{RECIPE['sprout']['id']}.json"):
        gcs.upload_with_gcloud(path, gcs.gs_join(RECIPE["sprout"]["path"], path.name))
    print(json.dumps(totals("sprout", ordered)))


def summed(records, field: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in records:
        for k, v in r.get(field, {}).items():
            out[k] = out.get(k, 0) + v
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def totals(kind: str, records) -> dict:
    records = list(records)
    out: dict = {"blocks": len(records), "with_data": sum(1 for r in records if r.get("rows" if kind == "seed" else "bytes"))}
    keys = ("rows", "bytes", "seconds") if kind == "seed" else ("segments", "pieces", "marked_cells", "bytes", "seconds", "fetch_seconds")
    for key in keys:
        out[key] = round(sum(r.get(key, 0) for r in records), 1)
    for field in (("by_class", "by_flag") if kind == "seed" else ("by_value",)):
        out[field] = summed(records, field)
    out["peak_memory_bytes_max"] = max((r.get("peak_memory_bytes", 0) for r in records), default=0)
    return out


# ---- submit --------------------------------------------------------------------------


def tile_plan(kind: str, pilot: str | None) -> dict:
    """Shards over the blocks with a COG. A pilot names its shards, for example 5-18-18,5-17-10."""
    rtiles = sys.modules.get("railways_tiles") or _load("railways_tiles", HERE / "tiles.py")
    records = sprout_records()
    missing = [b for b in blocks.all_blocks() if b not in records]
    if missing:
        raise SystemExit(f"{len(missing)} sprout blocks have no record, for example {missing[0]}")
    plan = rtiles.shard_plan(sorted(b for b, r in records.items() if r["bytes"]))
    if pilot:
        wanted = [s.strip() for s in pilot.split(",") if s.strip()]
        plan = [s for s in plan if s["id"] in wanted]
        if len(plan) != len(wanted):
            raise SystemExit(f"no shard among {', '.join(sorted(set(wanted) - {s['id'] for s in plan}))}")
    return {"kind": kind, "shards": plan, "pilot": bool(pilot)}


def pilot_blocks(pilot: str) -> list[str]:
    names = [b.strip() for b in pilot.split(",") if b.strip()]
    for name in names:
        blocks.corner(name)
    return names


def sprout_weights(seeds: dict[str, dict]) -> dict[str, float]:
    """Rail rows in and around each block. A block with rail near it burns a 1.6 billion-cell band, however few
    its rows; a block with none only writes a record."""
    weights = {b: sum(seeds[n]["rows"] for n in [b, *blocks.neighbours(b)]) for b in blocks.all_blocks()}
    return {b: (w + 50_000 if w else 0) for b, w in weights.items()}


def make_plan(kind: str, pilot: str | None) -> dict:
    if pilot:
        return {"kind": kind, "groups": [[b] for b in pilot_blocks(pilot)], "pilot": True}
    if kind == "seed":
        # The seed reads every segment row group that meets a block, rail or not: weigh by all segment rows.
        weights = blocks.footer_weights(json.loads((ROOT / "data" / "roads" / "footers.json").read_text()))
    else:
        seeds = seed_records()
        missing = [b for b in blocks.all_blocks() if b not in seeds]
        if missing:
            raise SystemExit(f"{len(missing)} seed blocks have no record, for example {missing[0]}: run the seed job first")
        weights = sprout_weights(seeds)
    return {"kind": kind, "groups": blocks.groups(weights, TASKS, 20_000.0), "pilot": False}


def batch_job(prefix: str, kind: str, tasks: int, wheel: str, pilot: bool, plan_name: str) -> dict:
    import shards  # tiles/shards.py, on the path roads/batch.py adds

    if kind in ("tiles", "merge"):
        command = (
            f"python3 /tmp/in/railways/tiles.py {'shard' if kind == 'tiles' else 'merge'} --plan /tmp/in/{plan_name} "
            "--work /tmp/work" + (" --verify-samples 16" if kind == "merge" else "")
        )
        code_files, parallelism = TILE_CODE_FILES, rb.TILE_PARALLELISM if kind == "tiles" else TASKS
    else:
        command = f"python3 /tmp/in/railways/batch.py run-{kind} --plan /tmp/in/{plan_name} --work /tmp/work" + (" --pilot-run" if pilot else "")
        code_files, parallelism = CODE_FILES, TASKS
    script = shards.bootstrap(prefix, wheel, (*code_files, RECIPE_COPY), plan_name) + command + "\n"
    return shards.job_spec(SHAPES[kind], script, tasks, parallelism, gcs.BATCH_ENV)


def job_name(kind: str, pilot: str | None) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
    label = "-pilot" if pilot else ""
    return f"railways-2026-10-{kind}{label}-{stamp}"


def command_submit(kind: str, pilot: str | None, approved: bool) -> None:
    import shards  # tiles/shards.py, on the path roads/batch.py adds

    tiled = kind in ("tiles", "merge")
    if tiled:
        if kind == "merge" and pilot:
            raise SystemExit("the merge has no pilot")
        plan = tile_plan(kind, pilot)
        if kind == "merge" and shards.store.exists(RECIPE["tiles"]["path"]):
            raise SystemExit(f"{RECIPE['tiles']['path']} exists: not overwritten")
    else:
        plan = make_plan(kind, pilot)
    work = DATA / "batch"
    work.mkdir(parents=True, exist_ok=True)
    wheel = shards.pmtiles_wheel(work) if tiled else rb.duckdb_wheel(work)
    prefix = scratch()
    name = job_name(kind, pilot)
    plan_name = f"{name}.plan.json"
    tasks = len(plan["shards"]) if kind == "tiles" else 1 if kind == "merge" else len(plan["groups"])
    config = batch_job(prefix, kind, tasks, wheel.name, bool(pilot), plan_name)
    recipe_copy = work / Path(RECIPE_COPY).name
    recipe_copy.write_text(json.dumps(RECIPE, default=str) + "\n")
    (work / "recipe.json").write_text(json.dumps(RECIPE, default=str) + "\n")  # the bootstrap fetches one
    (work / plan_name).write_text(json.dumps(plan) + "\n")
    config_path = work / f"{name}.json"
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    if tiled:
        print(f"job {name}: {tasks} task(s), {len(plan['shards'])} shards, spot {SHAPES[kind]['machine']}")
        if pilot:
            print(f"shards: {', '.join(s['id'] for s in plan['shards'])}")
    else:
        sizes = [len(g) for g in plan["groups"]]
        print(f"job {name}: {len(sizes)} task(s), {sum(sizes)} blocks, {min(sizes)}–{max(sizes)} a task, spot {SHAPES[kind]['machine']}")
        if pilot:
            print(f"blocks: {', '.join(b for g in plan['groups'] for b in g)}")
    print(f"config {config_path}")
    print(f"status: gcloud batch jobs describe {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"tasks:  gcloud batch tasks list --job={name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"cancel: gcloud batch jobs delete {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    if kind == "seed":
        print(f"output: {RECIPE['seed']['path']}")
    elif kind == "tiles":
        print(f"output: {gcs.gs_join(scratch(), 'tiles/shards/')}")
    elif kind == "merge":
        print(f"output: {RECIPE['tiles']['path']}")
    elif pilot:
        print(f"output: {gcs.gs_join(scratch(), 'pilot/')}")
    else:
        print(f"output: {gcs.gs_join(RECIPE['sprout']['path'], 'blocks/')}")
    if not approved:
        print("not submitted: pass --approved once the cost is approved")
        return
    for relative in dict.fromkeys(TILE_CODE_FILES if tiled else CODE_FILES):
        gcs.upload_with_gcloud(ROOT / relative, prefix + "code/" + relative)
    gcs.upload_with_gcloud(recipe_copy, prefix + "code/" + RECIPE_COPY)
    for path in (work / "recipe.json", work / plan_name, wheel):
        gcs.upload_with_gcloud(path, prefix + "code/" + path.name)
    gcs.gcloud(["services", "enable", "batch.googleapis.com"])
    gcs.gcloud(["batch", "jobs", "submit", name, f"--location={gcs.REGION}", f"--config={config_path}"])
    print(f"submitted {name}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("submit", "run-seed", "run-sprout", "collect", "records"))
    parser.add_argument("kind", nargs="?", choices=("seed", "sprout", "tiles", "merge"))
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--work", type=Path, default=Path("/tmp/work"))
    parser.add_argument("--pilot", nargs="?", const="", help="blocks, for example 30S_020E,50N_010E, or tiles shards, "
                        "for example 5-18-18; with records, the pilot's")
    parser.add_argument("--pilot-run", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--approved", action="store_true")
    args = parser.parse_args()
    if args.command == "submit":
        if not args.kind:
            parser.error("submit needs seed, sprout, tiles or merge")
        command_submit(args.kind, args.pilot or None, args.approved)
    elif args.command == "run-seed":
        run_seed(json.loads(args.plan.read_text()), args.work)
    elif args.command == "run-sprout":
        run_sprout(json.loads(args.plan.read_text()), args.work, args.pilot_run)
    elif args.command == "collect":
        command_collect()
    else:
        kind = args.kind or "seed"
        records = seed_records() if kind == "seed" else sprout_records(args.pilot is not None)
        print(json.dumps(totals(kind, records.values()), indent=1))


if __name__ == "__main__":
    main()
