#!/usr/bin/env python3
"""The global infrastructure seed and the power-lines and power-sites sprouts as Batch jobs in europe-west1.

The 648 blocks of 10° are split into at most 20 runs of similar weight, one Batch task each, as roads.
Each block writes its output, then a JSON record, so a rerun skips finished blocks. One sprout task
writes both sprouts, so each seed block is read once.

  python energy/batch.py submit seed --pilot 40N_000E             print the pilot job, submit nothing
  python energy/batch.py submit seed --pilot 40N_000E --approved  submit it
  python energy/batch.py submit seed --approved                   every block
  python energy/batch.py submit sprout --approved                 every block, after every seed block has a record
  python energy/batch.py collect                                  both VRTs and STAC files, after every sprout block
  python energy/batch.py records seed|sprout [--pilot]            totals from the records written so far
  python energy/batch.py submit tiles --pilot 5-15-11 [--approved] one power-lines shard
  python energy/batch.py submit tiles --approved                  every power-lines shard
  python energy/batch.py submit merge --approved                  after every shard has a record: merge, verify, publish
  python energy/batch.py submit sites --pilot 40N_000E [--approved] one block's power-sites archive, to scratch
  python energy/batch.py submit sites --approved                  the power-sites archive: every block, one Tippecanoe run

The power-lines archive is the roads shard and merge flow (roads/tiles.py) on the power-lines recipe. The
power-sites archive is one task on the places Tippecanoe image: the kept sites of every seed block, then Tippecanoe.

A seed pilot writes to the seed path, as the full run would. A sprout pilot writes to the scratch
prefix, because its neighbours' seed blocks may not exist yet. The helpers are roads/batch.py's.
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

eseed = _load("energy_seed", HERE / "seed.py")
esprout = _load("energy_sprout", HERE / "sprout.py")

TASKS = rb.TASKS
LAYERS = {"power-lines": rules.LINES, "power-sites": rules.SITES}
BANDS = {"power-lines": ("voltage",), "power-sites": ("source",)}
DATA = ROOT / "data" / "energy"
CODE_FILES = (
    "energy/batch.py", "energy/rules.py", "energy/seed.py", "energy/sprout.py",
    "roads/batch.py", "roads/blocks.py", "roads/seed.py", "roads/sprout.py", "sprout/cropland.py",
)
RECIPE_COPIES = [f"cookbook/recipes/{rules.LINES['id']}.json", f"cookbook/recipes/{rules.SITES['id']}.json"]
SHAPES = {
    "seed": {**rb.SHAPES["seed"]},
    # Two 40,000 × 40,000 byte bands are burned one after the other: 1.6 GB each, plus DuckDB.
    "sprout": {**rb.SHAPES["sprout"]},
    "tiles": {**rb.SHAPES["tiles"]},
    "merge": {**rb.SHAPES["merge"]},
    # One task: the kept sites of every seed block, then Tippecanoe over a million-odd features.
    "sites": {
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
TILE_CODE_FILES = (*rb.TILE_CODE_FILES, "sprout/cropland.py")
SITE_CODE_FILES = (*CODE_FILES, "energy/tiles.py", *rb.TILE_CODE_FILES)
SITES_IMAGE = "europe-west1-docker.pkg.dev/nature-watch-387210/places/places-tippecanoe:2.79.0"  # GDAL 3.11.4, Tippecanoe 2.79.0


def scratch() -> str:
    return f"gs://nature-watch-bucket/scratch/energy/{rules.LINES['seed']['id']}/"


def seed_object(block: str, suffix: str) -> str:
    return rb.seed_object(rules.LINES, block, suffix)


def sprout_object(layer: str, block: str, suffix: str, pilot: bool = False) -> str:
    if pilot:
        return gcs.gs_join(scratch(), f"pilot/{layer}/{block}.{suffix}")
    return rb.sprout_object(LAYERS[layer], block, suffix)


def record_object(block: str, pilot: bool) -> str:
    """One record per block for both sprouts, written after both COGs, beside the power-lines blocks."""
    return sprout_object("power-lines", block, "json", pilot)


# ---- seed task -----------------------------------------------------------------------


def run_seed(plan: dict, work: Path) -> None:
    rb.require_batch()
    work.mkdir(parents=True, exist_ok=True)
    con = rb.seedmod.connect(work, SHAPES["seed"]["duckdb_memory"])
    con.execute(f"SET s3_region='{rules.LINES['source']['s3_region']}'")
    source = f"read_parquet('{rules.LINES['source']['path']}')"
    for block in rb.task_blocks(plan):
        data, record_path = seed_object(block, "parquet"), seed_object(block, "json")
        if rb.is_complete(rb.read_record(record_path), data):
            print(f"skip {block}: already written", flush=True)
            continue
        local = work / f"{block}.parquet"
        result = eseed.write_block(con, source, blocks.bounds(block), local)
        if result["rows"]:
            rb.upload(local, data)
            local.unlink()
        record = {
            "block": block, "release": rules.LINES["source"]["release"], **result,
            "peak_memory_bytes": rb.seedmod.peak_memory_bytes(),
            "written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        rb.write_record(record_path, record)
        print(json.dumps(record), flush=True)


# ---- sprout task ---------------------------------------------------------------------


def sprout_complete(record: dict | None, block: str, pilot: bool) -> bool:
    if record is None:
        return False
    return all(rb.is_complete(record["layers"][layer], sprout_object(layer, block, "tif", pilot)) for layer in LAYERS)


def run_sprout(plan: dict, work: Path, pilot: bool) -> None:
    rb.require_batch()
    cache = work / "seed"
    cache.mkdir(parents=True, exist_ok=True)
    con = rb.seedmod.connect(work, SHAPES["sprout"]["duckdb_memory"])
    gcs.gdal.SetCacheMax(256 * 1024 * 1024)
    order = rb.task_blocks(plan)
    for position, block in enumerate(order):
        record_path = record_object(block, pilot)
        if sprout_complete(rb.read_record(record_path), block, pilot):
            print(f"skip {block}: already written", flush=True)
            continue
        started = time.perf_counter()
        found, missing = rb.neighbour_seeds(rules.LINES, block, pilot)
        found = [(name, r) for name, r in found if r.get("power_classes")]  # only blocks with power rows are fetched
        keep = {name for name, _ in found}
        if position + 1 < len(order):
            keep |= {order[position + 1], *blocks.neighbours(order[position + 1])}
        for path in cache.glob("*.parquet"):
            if path.stem not in keep:
                path.unlink()
        paths = [str(rb.fetch_seed(rules.LINES, name, r, cache)) for name, r in found]
        fetched = time.perf_counter() - started
        bounds = blocks.bounds(block)
        layers = {layer: {"features": 0, "marked_cells": 0, "by_value": {}, "bytes": 0} for layer in LAYERS}
        if paths:
            layers = esprout.burn_block(con, paths, bounds, work, lambda layer, local: rb.upload(local, sprout_object(layer, block, "tif", pilot)))
        pixel = rules.LINES["grid"]["pixel_size_deg"]
        west, north, cols, rows = esprout.roads_sprout.snapped(bounds, pixel, tuple(rules.LINES["grid"]["origin"]))
        record = {
            "block": block, "layers": layers, "width": cols, "height": rows, "transform": [west, pixel, 0, north, 0, -pixel],
            "seed_blocks": [name for name, _ in found], "seed_missing": missing,
            "fetch_seconds": round(fetched, 1), "seconds": round(time.perf_counter() - started, 1),
            "peak_memory_bytes": rb.seedmod.peak_memory_bytes(),
            "written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        rb.write_record(record_path, record)
        print(json.dumps(record), flush=True)


# ---- tiles --------------------------------------------------------------------------


def tiles_scratch() -> str:
    return gcs.gs_join(scratch(), "tiles/")


def roads_tiles():
    return sys.modules.get("roads_tiles") or _load("roads_tiles", ROOT / "roads" / "tiles.py")


def sprout_records() -> dict[str, dict]:
    return rb.fetch_records(gcs.gs_join(rules.LINES["sprout"]["path"], "blocks/"), DATA / "collect" / "sprout-records")


def tile_plan(kind: str, pilot: str | None) -> dict:
    """power-lines shards over the blocks with a COG. A pilot shard writes where the full run would."""
    records = sprout_records()
    missing = [b for b in blocks.all_blocks() if b not in records]
    if missing:
        raise SystemExit(f"{len(missing)} sprout blocks have no record, for example {missing[0]}")
    names = sorted(b for b, r in records.items() if r["layers"]["power-lines"]["bytes"])
    plan = roads_tiles().shard_plan(names)
    if pilot:
        plan = [s for s in plan if s["id"] == pilot]
        if not plan:
            raise SystemExit(f"no shard {pilot}")
    return {"kind": kind, "shards": plan, "pilot": bool(pilot)}


def sites_plan(pilot: str | None) -> dict:
    """The seed blocks with a plant, generator or substation row. A site is stored once, in its centre's block."""
    seeds = seed_records()
    kept = [b for b in blocks.all_blocks() if any(seeds.get(b, {}).get("power_classes", {}).get(c) for c in rules.SITE_CLASSES)]
    if pilot:
        if pilot not in kept:
            raise SystemExit(f"{pilot} has no site rows")
        kept = [pilot]
    return {"kind": "sites", "blocks": kept, "pilot": bool(pilot)}


def sites_dest(plan: dict) -> str:
    if plan["pilot"]:
        return gcs.gs_join(tiles_scratch(), f"pilot/power-sites-{plan['blocks'][0]}.pmtiles")
    return rules.SITES["tiles"]["path"]


def run_sites(plan: dict, work: Path) -> dict:
    """Write the kept sites of each block, their GeoJSON features, one Tippecanoe archive, then publish it."""
    import subprocess

    rb.require_batch()
    etiles = _load("energy_tiles", HERE / "tiles.py")
    store = etiles.roads_tiles.store
    started = time.perf_counter()
    work.mkdir(parents=True, exist_ok=True)
    cache, sites_dir = work / "seed", work / "sites"
    cache.mkdir(exist_ok=True)
    sites_dir.mkdir(exist_ok=True)
    con = rb.seedmod.connect(work, SHAPES["sites"]["duckdb_memory"])
    features_path = work / "power-sites.geojsons"
    written = 0
    with features_path.open("w") as handle:
        for block in plan["blocks"]:
            record = rb.read_record(seed_object(block, "json"))
            local = rb.fetch_seed(rules.LINES, block, record, cache)
            dest = sites_dir / f"{block}.parquet"
            kept = con.execute(
                f"COPY ({esprout.sites_query(f'read_parquet({chr(39)}{local}{chr(39)})')}) TO '{dest}' (FORMAT parquet)"
            ).fetchone()[0]
            local.unlink()
            if not kept:  # every power row was dropped; an empty file has no geometry type to read
                dest.unlink()
                print(f"{block}: no kept sites", flush=True)
                continue
            for feature in etiles.site_features_from(dest, con):
                handle.write(json.dumps(feature) + "\n")
                written += 1
            print(f"{block}: {written} features so far", flush=True)
    sites = f"read_parquet('{sites_dir}/*.parquet')"
    groups = con.execute(
        f"SELECT site_group, class, count(*), round(sum(area_m2) / 1e6, 3) FROM {sites} GROUP BY ALL ORDER BY 1, 2"
    ).fetchall()
    read = time.perf_counter()
    archive = work / "power-sites.pmtiles"
    subprocess.run(etiles.tippecanoe_args(features_path, archive), check=True)
    built = time.perf_counter()
    by_zoom: dict[int, dict] = {}
    for (z, _x, _y), data in etiles.pyramid.read_archive(archive):
        stat = by_zoom.setdefault(z, {"tiles": 0, "bytes": 0, "largest": 0})
        stat["tiles"] += 1
        stat["bytes"] += len(data)
        stat["largest"] = max(stat["largest"], len(data))
    zooms = sorted(by_zoom)
    if not zooms or zooms[0] > etiles.SITE_MIN_ZOOM or zooms[-1] < etiles.SITE_POINT_MAX_ZOOM + 1:
        raise SystemExit(f"the archive holds zooms {zooms}, expected {etiles.SITE_MIN_ZOOM}–{etiles.SITE_MAX_ZOOM}")
    dest = sites_dest(plan)
    if not plan["pilot"] and store.exists(dest):
        raise SystemExit(f"{dest} exists: not overwritten")
    store.upload_archive(archive, dest)
    result = {
        "archive": dest, "blocks": len(plan["blocks"]), "features_written": written,
        "sites": [{"group": g, "class": c, "features": n, "km2": a} for g, c, n, a in groups],
        "bytes": archive.stat().st_size, "zooms": {str(z): by_zoom[z] for z in zooms},
        "read_seconds": round(read - started, 1), "tippecanoe_seconds": round(built - read, 1),
    }
    if not plan["pilot"]:
        store.set_cache_control(dest, etiles.roads_tiles.shards.CACHE_CONTROL)
        result["range_check"] = store.check_range(dest)
        result["cache_control"] = etiles.roads_tiles.shards.CACHE_CONTROL
    result.update(wall_seconds=round(time.perf_counter() - started, 1), peak_memory_bytes=rb.seedmod.peak_memory_bytes(),
                  written=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    record = gcs.gs_join(tiles_scratch(), ("pilot/" if plan["pilot"] else "") + f"power-sites-{'-'.join(plan['blocks'][:1]) if plan['pilot'] else 'all'}.json")
    store.write_json(record, result)
    print("sites " + json.dumps(result), flush=True)
    return result


# ---- collect -------------------------------------------------------------------------


def layer_records(records: list[dict], layer: str) -> list[dict]:
    """A block record in the shape roads' VRT and STAC writers read, for one sprout."""
    return [{**{k: r[k] for k in ("block", "width", "height", "transform")}, "bytes": r["layers"][layer]["bytes"]} for r in records]


def command_collect() -> None:
    work = DATA / "collect"
    records = rb.fetch_records(gcs.gs_join(rules.LINES["sprout"]["path"], "blocks/"), work / "records")
    missing = [b for b in blocks.all_blocks() if b not in records]
    if missing:
        raise SystemExit(f"{len(missing)} sprout blocks have no record, for example {missing[0]}")
    ordered = [records[b] for b in blocks.all_blocks()]
    for layer, recipe in LAYERS.items():
        out = work / layer
        out.mkdir(parents=True, exist_ok=True)
        per_layer = layer_records(ordered, layer)
        vrt = out / f"{rb.stem(recipe)}.vrt"
        vrt.write_text(rb.vrt_text(recipe, per_layer, BANDS[layer]))
        collection, item = rb.stac_documents(recipe, per_layer, BANDS[layer])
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
        for field in ("by_subtype", "power_classes"):
            summed: dict[str, int] = {}
            for r in records:
                for k, v in r.get(field, {}).items():
                    summed[k] = summed.get(k, 0) + v
            out[field] = dict(sorted(summed.items(), key=lambda kv: -kv[1]))
    else:
        for layer in LAYERS:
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
    return rb.fetch_records(rules.LINES["seed"]["path"], DATA / "collect" / "seed-records")


def make_plan(kind: str, pilot: str | None) -> dict:
    if pilot:
        blocks.corner(pilot)
        return {"kind": kind, "groups": [[pilot]], "pilot": True}
    if kind == "seed":
        weights = blocks.footer_weights(json.loads((DATA / "footers.json").read_text()))
        minimum = 20_000.0  # a block with no footer still lists the footers and runs a query
    else:
        seeds = seed_records()
        missing = [b for b in blocks.all_blocks() if b not in seeds]
        if missing:
            raise SystemExit(f"{len(missing)} seed blocks have no record, for example {missing[0]}: run the seed job first")
        power = {b: sum(r.get("power_classes", {}).values()) for b, r in seeds.items()}
        # A block with power near it burns two 1.6 billion-cell bands, however few its features.
        weights = {b: sum(power[n] for n in [b, *blocks.neighbours(b)]) for b in blocks.all_blocks()}
        weights = {b: (w + 2_000_000 if w else 0) for b, w in weights.items()}
        minimum = 20_000.0
    return {"kind": kind, "groups": blocks.groups(weights, TASKS, minimum), "pilot": False}


def batch_job(prefix: str, kind: str, tasks: int, wheel: str, pilot: bool, plan_name: str = "plan.json") -> dict:
    import shards  # tiles/shards.py, on the path roads/batch.py adds

    plan = f"/tmp/in/{plan_name}"
    if kind in ("tiles", "merge"):
        command = (
            f"python3 /tmp/in/roads/tiles.py {'shard' if kind == 'tiles' else 'merge'} --recipe /tmp/in/recipe.json "
            f"--plan {plan} --work /tmp/work --scratch {tiles_scratch()}" + (" --verify-samples 16" if kind == "merge" else "")
        )
        code_files = TILE_CODE_FILES
    else:
        command = f"python3 /tmp/in/energy/batch.py run-{kind} --plan {plan} --work /tmp/work" + (" --pilot-run" if pilot else "")
        code_files = (*SITE_CODE_FILES, *RECIPE_COPIES) if kind == "sites" else (*CODE_FILES, *RECIPE_COPIES)
    parallelism = rb.TILE_PARALLELISM if kind == "tiles" else TASKS
    script = shards.bootstrap(prefix, wheel, code_files, plan_name) + command + "\n"
    spec = shards.job_spec(SHAPES[kind], script, tasks, parallelism, gcs.BATCH_ENV)
    if kind == "sites":
        spec["taskGroups"][0]["taskSpec"]["runnables"][0]["container"]["imageUri"] = SITES_IMAGE
    return spec


def job_name(kind: str, pilot: str | None) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
    label = f"-pilot-{pilot.lower().replace('_', '-')}" if pilot else ""
    return f"energy-2026-10-{kind}{label}-{stamp}"


def command_submit(kind: str, pilot: str | None, approved: bool) -> None:
    import shards

    if kind in ("tiles", "merge"):
        if kind == "merge" and pilot:
            raise SystemExit("the merge has no pilot")
        plan = tile_plan(kind, pilot)
        if kind == "merge" and roads_tiles().store.exists(rules.LINES["tiles"]["path"]):
            raise SystemExit(f"{rules.LINES['tiles']['path']} exists: not overwritten")
    elif kind == "sites":
        plan = sites_plan(pilot)
        if not pilot and roads_tiles().store.exists(rules.SITES["tiles"]["path"]):
            raise SystemExit(f"{rules.SITES['tiles']['path']} exists: not overwritten")
    else:
        plan = make_plan(kind, pilot)
    work = DATA / "batch"
    work.mkdir(parents=True, exist_ok=True)
    tiled = kind in ("tiles", "merge")
    wheel = shards.pmtiles_wheel(work) if tiled else rb.duckdb_wheel(work)
    prefix = scratch()
    name = job_name(kind, pilot)
    plan_name = f"{name}.plan.json"
    tasks = len(plan["shards"]) if kind == "tiles" else 1 if kind in ("merge", "sites") else len(plan["groups"])
    config = batch_job(prefix, kind, tasks, wheel.name, bool(pilot), plan_name)
    copies = {}
    for relative, recipe in zip(RECIPE_COPIES, (rules.LINES, rules.SITES)):
        copies[relative] = work / Path(relative).name
        copies[relative].write_text(json.dumps(recipe, default=str) + "\n")
    (work / "recipe.json").write_text(json.dumps(rules.LINES, default=str) + "\n")  # the bootstrap fetches one
    (work / plan_name).write_text(json.dumps(plan) + "\n")
    config_path = work / f"{name}.json"
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    shape = SHAPES[kind]
    if kind in ("tiles", "merge"):
        print(f"job {name}: {tasks} task(s), {len(plan['shards'])} shards, spot {shape['machine']}")
    elif kind == "sites":
        print(f"job {name}: 1 task, {len(plan['blocks'])} blocks, spot {shape['machine']}, image {SITES_IMAGE}")
    else:
        sizes = [len(g) for g in plan["groups"]]
        print(f"job {name}: {len(sizes)} task(s), {sum(sizes)} blocks, {min(sizes)}–{max(sizes)} a task, spot {shape['machine']}")
    print(f"config {config_path}")
    print(f"status: gcloud batch jobs describe {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"tasks:  gcloud batch tasks list --job={name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"cancel: gcloud batch jobs delete {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    if kind == "seed":
        print(f"output: {rules.LINES['seed']['path']}")
    elif kind == "tiles":
        print(f"output: {gcs.gs_join(tiles_scratch(), 'shards/')}")
    elif kind == "merge":
        print(f"output: {rules.LINES['tiles']['path']}")
    elif kind == "sites":
        print(f"output: {sites_dest(plan)}")
    elif pilot:
        print(f"output: {gcs.gs_join(scratch(), 'pilot/')}")
    else:
        print(f"output: {', '.join(gcs.gs_join(r['sprout']['path'], 'blocks/') for r in LAYERS.values())}")
    if not approved:
        print("not submitted: pass --approved once the cost is approved")
        return
    code = TILE_CODE_FILES if tiled else SITE_CODE_FILES if kind == "sites" else CODE_FILES
    for relative in dict.fromkeys(code):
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
    parser.add_argument("command", choices=("submit", "run-seed", "run-sprout", "run-sites", "collect", "records"))
    parser.add_argument("kind", nargs="?", choices=("seed", "sprout", "tiles", "merge", "sites"))
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--work", type=Path, default=Path("/tmp/work"))
    parser.add_argument("--pilot", nargs="?", const="", help="one block, for example 40N_000E; with records, the pilot's")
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
    elif args.command == "run-sites":
        run_sites(json.loads(args.plan.read_text()), args.work)
    elif args.command == "collect":
        command_collect()
    else:
        if args.kind == "seed":
            records = seed_records()
        else:
            prefix = gcs.gs_join(scratch(), "pilot/power-lines/") if args.pilot is not None else gcs.gs_join(rules.LINES["sprout"]["path"], "blocks/")
            records = rb.fetch_records(prefix, DATA / "collect" / "sprout-records")
        print(json.dumps(totals(args.kind or "seed", records.values()), indent=1))


if __name__ == "__main__":
    main()
