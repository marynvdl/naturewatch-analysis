#!/usr/bin/env python3
"""The global Overture base/water seed and the dams and water-works sprouts as Batch jobs in europe-west1.

The 648 blocks of 10° are split into at most 20 runs of similar weight, one Batch task each, as roads and energy.
Each block writes its output, then a JSON record, so a rerun skips finished blocks. One sprout task writes both
sprouts, so each seed block is read once. The Global Dam Watch seed is written on the laptop (water/seed.py gdw-seed).

  python water/batch.py submit seed --pilot 10N_100E             print the pilot job, submit nothing
  python water/batch.py submit seed --pilot 10N_100E --approved  submit it
  python water/batch.py submit seed --approved                   every block
  python water/batch.py submit sprout --approved                 every block, after every seed block has a record
  python water/batch.py collect                                  both VRTs and STAC files, after every sprout block
  python water/batch.py records seed|sprout [--pilot]            totals from the records written so far

A sprout block reads the water seed and the Energy infrastructure seed of itself and its eight neighbours, and the
whole Global Dam Watch seed. A seed pilot writes to the seed path, as the full run would. A sprout pilot writes to the
scratch prefix, because its neighbours' water seed blocks may not exist yet. The helpers are roads/batch.py's.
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

import rules  # noqa: E402  water/rules.py

wseed = _load("water_seed", HERE / "seed.py")
wsprout = _load("water_sprout", HERE / "sprout.py")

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
SHAPES = {
    "seed": {**rb.SHAPES["seed"]},
    # Four 40,000 × 40,000 byte bands, two at a time: 3.2 GB, plus DuckDB.
    "sprout": {**rb.SHAPES["sprout"]},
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


def run_seed(plan: dict, work: Path) -> None:
    rb.require_batch()
    work.mkdir(parents=True, exist_ok=True)
    con = rb.seedmod.connect(work, SHAPES["seed"]["duckdb_memory"])
    con.execute(f"SET s3_region='{SOURCE['s3_region']}'")
    source = f"read_parquet('{SOURCE['path']}')"
    for block in rb.task_blocks(plan):
        data, record_path = rb.seed_object(WATER, block, "parquet"), rb.seed_object(WATER, block, "json")
        if rb.is_complete(rb.read_record(record_path), data):
            print(f"skip {block}: already written", flush=True)
            continue
        local = work / f"{block}.parquet"
        result = wseed.write_block(con, source, blocks.bounds(block), local)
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


def sprout_complete(record: dict | None, block: str, pilot: bool) -> bool:
    if record is None:
        return False
    return all(rb.is_complete(record["layers"][layer], sprout_object(layer, block, "tif", pilot)) for layer in RECIPES)


def infra_rows(record: dict) -> int:
    """The Energy seed rows a water sprout may keep: the water and utility subtypes."""
    return sum(record.get("by_subtype", {}).get(s, 0) for s in INFRA_SUBTYPES)


def needed(found: list[tuple[str, dict]], infra: bool) -> list[tuple[str, dict]]:
    """The seed blocks worth fetching: an infrastructure block only when it has water or utility rows."""
    return [(name, r) for name, r in found if (infra_rows(r) if infra else r.get("rows"))]


def fetch_gdw(work: Path) -> dict[str, str]:
    out = {}
    for part in GDW_PARTS:
        local = work / "gdw" / f"{part}.parquet"
        local.parent.mkdir(parents=True, exist_ok=True)
        if not local.exists():
            gcs.vsi_copy(gcs.gs_to_vsi(gcs.gs_join(GDW_PATH, f"{part}.parquet")), str(local))
        out[part] = str(local)
    return out


def run_sprout(plan: dict, work: Path, pilot: bool) -> None:
    rb.require_batch()
    caches = {"infra": work / "seed-infra", "water": work / "seed-water"}
    for cache in caches.values():
        cache.mkdir(parents=True, exist_ok=True)
    con = rb.seedmod.connect(work, SHAPES["sprout"]["duckdb_memory"])
    gcs.gdal.SetCacheMax(256 * 1024 * 1024)
    gdw = fetch_gdw(work)
    order = rb.task_blocks(plan)
    for position, block in enumerate(order):
        record_path = record_object(block, pilot)
        if sprout_complete(rb.read_record(record_path), block, pilot):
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
        layers = {layer: {"features": 0, "marked_cells": 0, "by_value": {}, "bytes": 0} for layer in RECIPES}
        if paths["infra"] or paths["water"] or wsprout_has_gdw(con, gdw, bounds):
            sources = wsprout.block_sources(con, paths["infra"], paths["water"], gdw, bounds)
            layers = wsprout.burn_block(con, sources, bounds, work,
                                        lambda layer, local: rb.upload(local, sprout_object(layer, block, "tif", pilot)))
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


def command_collect() -> None:
    work = DATA / "collect"
    records = sprout_records()
    missing = [b for b in blocks.all_blocks() if b not in records]
    if missing:
        raise SystemExit(f"{len(missing)} sprout blocks have no record, for example {missing[0]}")
    ordered = [records[b] for b in blocks.all_blocks()]
    for layer in RECIPES:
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
    print(json.dumps(totals("sprout", ordered)))


def totals(kind: str, records) -> dict:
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
    else:
        for layer in RECIPES:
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


def make_plan(kind: str, pilot: str | None) -> dict:
    if pilot:
        blocks.corner(pilot)
        return {"kind": kind, "groups": [[pilot]], "pilot": True}
    if kind == "seed":
        weights = blocks.footer_weights(json.loads((DATA / "footers-base-water.json").read_text()))
    else:
        seeds = seed_records()
        missing = [b for b in blocks.all_blocks() if b not in seeds]
        if missing:
            raise SystemExit(f"{len(missing)} seed blocks have no record, for example {missing[0]}: run the seed job first")
        weights = sprout_weights(seeds, infra_records())
    return {"kind": kind, "groups": blocks.groups(weights, TASKS, 20_000.0), "pilot": False}


def batch_job(prefix: str, kind: str, tasks: int, wheel: str, pilot: bool, plan_name: str) -> dict:
    import shards  # tiles/shards.py, on the path roads/batch.py adds

    command = f"python3 /tmp/in/water/batch.py run-{kind} --plan /tmp/in/{plan_name} --work /tmp/work" + (" --pilot-run" if pilot else "")
    script = shards.bootstrap(prefix, wheel, (*CODE_FILES, *RECIPE_COPIES), plan_name) + command + "\n"
    return shards.job_spec(SHAPES[kind], script, tasks, TASKS, gcs.BATCH_ENV)


def job_name(kind: str, pilot: str | None) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
    label = f"-pilot-{pilot.lower().replace('_', '-')}" if pilot else ""
    return f"water-2026-10-{kind}{label}-{stamp}"


def gdw_uploaded() -> bool:
    import subprocess

    listed = subprocess.run(["gcloud", "storage", "ls", GDW_PATH], capture_output=True, text=True).stdout
    return all(gcs.gs_join(GDW_PATH, f"{p}.parquet") in listed.split() for p in GDW_PARTS)


def command_submit(kind: str, pilot: str | None, approved: bool) -> None:
    plan = make_plan(kind, pilot)
    work = DATA / "batch"
    work.mkdir(parents=True, exist_ok=True)
    wheel = rb.duckdb_wheel(work)
    prefix = scratch()
    name = job_name(kind, pilot)
    plan_name = f"{name}.plan.json"
    tasks = len(plan["groups"])
    config = batch_job(prefix, kind, tasks, wheel.name, bool(pilot), plan_name)
    copies = {}
    for relative, recipe in zip(RECIPE_COPIES, RECIPES.values()):
        copies[relative] = work / Path(relative).name
        copies[relative].write_text(json.dumps(recipe, default=str) + "\n")
    (work / "recipe.json").write_text(json.dumps(rules.DAMS, default=str) + "\n")  # the bootstrap fetches one
    (work / plan_name).write_text(json.dumps(plan) + "\n")
    config_path = work / f"{name}.json"
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    sizes = [len(g) for g in plan["groups"]]
    print(f"job {name}: {len(sizes)} task(s), {sum(sizes)} blocks, {min(sizes)}–{max(sizes)} a task, spot {SHAPES[kind]['machine']}")
    print(f"config {config_path}")
    print(f"status: gcloud batch jobs describe {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"tasks:  gcloud batch tasks list --job={name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"cancel: gcloud batch jobs delete {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    if kind == "seed":
        print(f"output: {WATER['seed']['path']}")
    elif pilot:
        print(f"output: {gcs.gs_join(scratch(), 'pilot/')}")
    else:
        print(f"output: {', '.join(gcs.gs_join(r['sprout']['path'], 'blocks/') for r in RECIPES.values())}")
    if not approved:
        print("not submitted: pass --approved once the cost is approved")
        return
    if kind == "sprout" and not gdw_uploaded():
        raise SystemExit(f"no Global Dam Watch seed at {GDW_PATH}: run python water/seed.py gdw-seed --upload")
    for relative in CODE_FILES:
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
    parser.add_argument("command", choices=("submit", "run-seed", "run-sprout", "collect", "records"))
    parser.add_argument("kind", nargs="?", choices=("seed", "sprout"))
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--work", type=Path, default=Path("/tmp/work"))
    parser.add_argument("--pilot", nargs="?", const="", help="one block, for example 10N_100E; with records, the pilot's")
    parser.add_argument("--pilot-run", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--approved", action="store_true")
    args = parser.parse_args()
    if args.command == "submit":
        if not args.kind:
            parser.error("submit needs seed or sprout")
        command_submit(args.kind, args.pilot or None, args.approved)
    elif args.command == "run-seed":
        run_seed(json.loads(args.plan.read_text()), args.work)
    elif args.command == "run-sprout":
        run_sprout(json.loads(args.plan.read_text()), args.work, args.pilot_run)
    elif args.command == "collect":
        command_collect()
    else:
        records = seed_records() if args.kind == "seed" else sprout_records(args.pilot is not None)
        print(json.dumps(totals(args.kind or "seed", records.values()), indent=1))


if __name__ == "__main__":
    main()
