#!/usr/bin/env python3
"""The dam records and the v6 Water tiles as Batch jobs in europe-west1 (Dam Years task 02). The helpers are
water/batch.py's and roads/batch.py's.

  python dams/sources.py prepare --upload                  the prepared year sources, which the records job reads
  python dams/batch.py submit records --pilot 30S_030E      print the pilot job, submit nothing; --approved submits it
  python dams/batch.py submit records --approved            every block that stores a Water feature
  python dams/batch.py records [--pilot]                    totals from the block records written so far
  python dams/batch.py merge [--pilot]                      on this computer: dams/merge.py over the block records
                                                            and the app's approved edits (the hosted database, with
                                                            SUPABASE_ACCESS_TOKEN), then upload the merged files
  python dams/batch.py submit tiles [--pilot] [--approved]  water.pmtiles v6 from the block shapes and the index

Records job, one task per run of blocks (spot e2-standard-4, on the places Tippecanoe image for pmtiles). Each block reads its v3 water seed and its own and its
neighbours' Energy dams, writes the v3 dam and works rows (water/tiles.py), then dams/records.py with the Overture
stream lines of the block. It writes dams.parquet, matches.parquet and <block>.json to the records path, and
shapes.parquet and works.parquet to the scratch prefix for the tiles job. A rerun skips blocks with a record.
A pilot writes everything under scratch/dams/pilot/.

Tiles job, one task on the places Tippecanoe image (spot e2-standard-8): every block's shapes and works and the
index's points, then one Tippecanoe run (dams/tiles.py).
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
sys.path.insert(0, str(HERE))


def _load(name: str, path: Path):
    module = sys.modules.get(name)
    if module is None:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return module


wb = _load("water_batch", ROOT / "water" / "batch.py")  # seeds, GDW, block plan
rb, gcs, blocks = wb.rb, wb.gcs, wb.blocks

RECIPE_PATH = ROOT / "cookbook" / "recipes" / "dam-records-v2.yaml"
RECORDS = "gs://nature-watch-bucket/seeds/dams/records/2026-10/v2/"
SOURCES = "gs://nature-watch-bucket/seeds/dams/sources/"
SOURCE_FILES = ("wikidata.parquet", "register_us.parquet", "register_no.parquet")
STREAMS = "read_parquet('s3://overturemaps-us-west-2/release/2026-10-21.0/theme=base/type=water/*.parquet')"
DATA = ROOT / "data" / "dams" / "batch"
SHAPELY_VERSION = "2.1.2"
DAM_FILES = ("dams/batch.py", "dams/records.py", "dams/model.py", "dams/barrier.py", "dams/match.py", "dams/tiles.py")
CODE_FILES = (*wb.TILE_CODE_FILES, *DAM_FILES)
RECIPE_COPIES = (*wb.RECIPE_COPIES, "cookbook/recipes/dam-records-v2.json")
SHAPES = {"records": {**rb.SHAPES["seed"]}, "tiles": {**rb.SHAPES["vector"]}}


def recipe() -> dict:
    import yaml

    return yaml.safe_load(RECIPE_PATH.read_text())


def scratch(pilot: bool = False) -> str:
    return "gs://nature-watch-bucket/scratch/dams/" + ("pilot/" if pilot else "")


def records_prefix(pilot: bool) -> str:
    """Where the block records and the merged records go: the records path, or the pilot's scratch."""
    return gcs.gs_join(scratch(True), "records/") if pilot else RECORDS


def block_object(block: str, name: str, pilot: bool) -> str:
    """A block's Parquet files and its JSON, beside the records. The shapes stay, so tiles can be rebuilt from them."""
    if name == "json":
        return gcs.gs_join(records_prefix(pilot), f"blocks/{block}.json")
    return gcs.gs_join(records_prefix(pilot), f"blocks/{block}/{name}")


# ---- records task ----------------------------------------------------------------------


def fetch_sources(work: Path) -> Path:
    folder = work / "sources"
    folder.mkdir(parents=True, exist_ok=True)
    for name in SOURCE_FILES:
        if not (folder / name).exists():
            gcs.vsi_copy(gcs.gs_to_vsi(gcs.gs_join(SOURCES, name)), str(folder / name))
    return folder


def run_records(plan: dict, work: Path) -> None:
    import records  # dams/records.py

    rb.require_batch()
    pilot = plan["pilot"]
    caches = {"infra": work / "seed-infra", "water": work / "seed-water"}
    for cache in caches.values():
        cache.mkdir(parents=True, exist_ok=True)
    con = rb.seedmod.connect(work, SHAPES["records"]["duckdb_memory"])
    con.execute("SET s3_region='us-west-2'")
    wtiles = wb.tiles_module()
    gdw = wb.fetch_gdw(work)
    sources = fetch_sources(work)
    order = rb.task_blocks(plan)
    for position, block in enumerate(order):
        if rb.read_record(block_object(block, "json", pilot)) is not None:
            print(f"skip {block}: already written", flush=True)
            continue
        started = time.perf_counter()
        infra_found, _ = rb.neighbour_seeds(wb.INFRA, block, False)
        water_found, _ = rb.neighbour_seeds(wb.WATER, block, False)
        infra_found = [(n, r) for n, r in wb.needed(infra_found, True) if n == block or r.get("by_subtype", {}).get("water")]
        water_found = [(n, r) for n, r in wb.needed(water_found, False) if n == block]
        keep = {order[position + 1], *blocks.neighbours(order[position + 1])} if position + 1 < len(order) else set()
        local = {}
        for kind, found, recipe_ in (("infra", infra_found, wb.INFRA), ("water", water_found, wb.WATER)):
            names = {name for name, _ in found} | keep
            for path in caches[kind].glob("*.parquet"):
                if path.stem not in names:
                    path.unlink()
            local[kind] = {name: str(rb.fetch_seed(recipe_, name, r, caches[kind])) for name, r in found}
        fetched = time.perf_counter() - started
        bounds = blocks.bounds(block)
        out = work / "block"
        for path in out.glob("*"):
            path.unlink()
        out.mkdir(parents=True, exist_ok=True)
        sources_sql = wtiles.block_sources(con, bounds, local["infra"].get(block),
                                           [p for n, p in local["infra"].items() if n != block], local["water"].get(block), gdw)
        dams_rows, works_rows = out / "features-dams.parquet", out / "works.parquet"
        rows = wtiles.write_block_features(con, sources_sql, dams_rows, works_rows)
        result = {"rows": rows}
        if dams_rows.exists():
            result.update(records.block_records(con, dams_rows, gdw["barriers"], list(local["infra"].values()), sources,
                                                bounds, out, STREAMS))
        written = {}
        for name in ("dams.parquet", "matches.parquet", "shapes.parquet", "works.parquet"):
            path = out / name
            if path.exists():
                rb.upload(path, block_object(block, name, pilot))
                written[name] = path.stat().st_size
        record = {
            "block": block, **result, "bytes": written, "fetch_seconds": round(fetched, 1),
            "seconds": round(time.perf_counter() - started, 1), "peak_memory_bytes": rb.seedmod.peak_memory_bytes(),
            "written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        rb.write_record(block_object(block, "json", pilot), record)
        print(json.dumps(record), flush=True)


# ---- tiles task --------------------------------------------------------------------------


def run_tiles(plan: dict, work: Path) -> dict:
    tiles = _load("dams_tiles", HERE / "tiles.py")  # by path: the repo's tiles/ folder is on sys.path too

    rb.require_batch()
    pilot = plan["pilot"]
    started = time.perf_counter()
    work.mkdir(parents=True, exist_ok=True)
    con = rb.seedmod.connect(work, SHAPES["tiles"]["duckdb_memory"])
    index = work / "index.parquet"
    gcs.vsi_copy(gcs.gs_to_vsi(gcs.gs_join(records_prefix(pilot), "index.parquet")), str(index))
    con.execute(f"CREATE TEMP TABLE idx AS SELECT * FROM read_parquet('{index}')")
    geojson = work / "water.geojsons"
    counts: dict[str, int] = {}

    def write(handle, features):
        for feature in features:
            layer = feature["tippecanoe"]["layer"]
            counts[layer] = counts.get(layer, 0) + 1
            handle.write(json.dumps(feature) + "\n")

    with geojson.open("w") as handle:
        write(handle, tiles.point_features(con, "idx"))
        for block in plan["blocks"]:
            record = rb.read_record(block_object(block, "json", pilot))
            for name in ("shapes.parquet", "works.parquet"):
                local = work / name
                local.unlink(missing_ok=True)
                if record and name in record.get("bytes", {}):
                    gcs.vsi_copy(gcs.gs_to_vsi(block_object(block, name, pilot)), str(local))
            write(handle, tiles.shape_features(con, work / "shapes.parquet", "idx"))
            if (work / "works.parquet").exists():
                write(handle, tiles.work_features(con, work / "works.parquet"))
            print(f"{block}: {counts}", flush=True)
    read = time.perf_counter()
    archive = work / "water.pmtiles"
    subprocess.run(tiles.tippecanoe_args(geojson, archive), check=True)
    built = time.perf_counter()
    published = rb.publish_vector(archive, tiles_dest(plan), pilot, tiles.MIN_ZOOM, tiles.MAX_ZOOM)
    result = {
        "archive": published["archive"], "blocks": len(plan["blocks"]), "features": counts,
        "bytes": published["bytes"], "zooms": published["zooms"],
        "read_seconds": round(read - started, 1), "tippecanoe_seconds": round(built - read, 1),
        **{k: published[k] for k in ("range_check", "cache_control") if k in published},
        "wall_seconds": round(time.perf_counter() - started, 1), "peak_memory_bytes": rb.seedmod.peak_memory_bytes(),
        "written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    rb.write_record(gcs.gs_join(scratch(pilot), "tiles.json"), result)
    print("tiles " + json.dumps(result), flush=True)
    return result


def tiles_dest(plan: dict) -> str:
    if plan["pilot"]:
        return gcs.gs_join(scratch(True), "water.pmtiles")
    return recipe_tiles_path()


def recipe_tiles_path() -> str:
    copy = RECIPE_PATH.with_suffix(".json")
    data = json.loads(copy.read_text()) if copy.exists() else recipe()
    return data["tiles"]["path"]


# ---- plans, merge, submit ----------------------------------------------------------------


def block_records(pilot: bool) -> dict[str, dict]:
    return rb.fetch_records(gcs.gs_join(records_prefix(pilot), "blocks/"), DATA / ("pilot-v2" if pilot else "all-v2") / "records")


def make_plan(kind: str, pilot: str | None) -> dict:
    """Records: the blocks that store a Water feature (water/batch.py tiles_plan), in runs of similar seed rows.
    Tiles: the blocks with a record."""
    if kind == "tiles":
        found = block_records(pilot is not None)
        if pilot is not None and pilot != "":
            found = {b: r for b, r in found.items() if b in pilot.split(",")}
        return {"kind": "tiles", "blocks": sorted(found, key=blocks.all_blocks().index), "pilot": bool(pilot is not None)}
    if pilot:
        names = pilot.split(",")
        for name in names:
            blocks.corner(name)
        return {"kind": kind, "groups": [names], "pilot": True}
    kept = wb.tiles_plan(None)["blocks"]
    water, infra = wb.seed_records(), wb.infra_records()
    weights = {b: water.get(b, {}).get("rows", 0) + wb.infra_rows(infra.get(b, {})) + 50_000 for b in kept}
    groups = [[b for b in g if b in weights] for g in blocks.groups(weights, rb.TASKS, 0.0)]
    return {"kind": kind, "groups": [g for g in groups if g], "pilot": False}


def command_merge(pilot: bool) -> None:
    import edits  # dams/edits.py
    import load  # dams/load.py
    import merge  # dams/merge.py

    found = block_records(pilot)
    if not pilot:
        expected = set(wb.tiles_plan(None)["blocks"])
        missing = sorted(expected - set(found))
        if missing:
            raise SystemExit(f"{len(missing)} blocks have no record, for example {missing[0]}")
    local = DATA / ("pilot-v2" if pilot else "all-v2")
    dirs = []
    for block, record in found.items():
        folder = local / "blocks" / block
        folder.mkdir(parents=True, exist_ok=True)
        dirs.append(folder)
    # one call for every block: a call per file took 35 minutes
    gcs.gcloud(["storage", "rsync", "-r", r"--exclude=.*(shapes|works)\.parquet$|.*\.json$",
                gcs.gs_join(records_prefix(pilot), "blocks"), str(local / "blocks")])
    out = local / "merged"
    out.mkdir(parents=True, exist_ok=True)
    conn = load.importer().open_connection()
    try:
        approved = edits.fetch(conn)
    finally:
        conn.rollback()
        conn.close()
    print(f"{len(approved)} approved edits")
    edits.write(out / edits.NAME, approved)
    summary = merge.merge(dirs, out, edits=out / edits.NAME)
    print(json.dumps(summary, indent=1))
    for name in ("dams.parquet", "index.parquet", "summary.json", edits.NAME):
        gcs.upload_with_gcloud(out / name, gcs.gs_join(records_prefix(pilot), name))


def command_totals(pilot: bool) -> None:
    found = list(block_records(pilot).values())
    out: dict = {"blocks": len(found)}
    for key in ("dams", "shapes", "wall_less_reservoirs", "streams_read", "crossing", "seconds", "fetch_seconds"):
        out[key] = round(sum(r.get(key, 0) for r in found), 1)
    for key in ("barrier", "matches", "rows"):
        summed: dict[str, int] = {}
        for r in found:
            for k, v in r.get(key, {}).items():
                summed[k] = summed.get(k, 0) + v
        out[key] = summed
    out["bytes"] = sum(sum(r.get("bytes", {}).values()) for r in found)
    out["peak_memory_bytes_max"] = max((r.get("peak_memory_bytes", 0) for r in found), default=0)
    out["slowest"] = sorted(((r["seconds"], r["block"]) for r in found), reverse=True)[:5]
    print(json.dumps(out, indent=1))


def shapely_wheel(work: Path) -> Path:
    """Shapely for the GDAL container, which has numpy but not shapely."""
    found = list(work.glob(f"shapely-{SHAPELY_VERSION}-*.whl"))
    if not found:
        subprocess.run([sys.executable, "-m", "pip", "download", f"shapely=={SHAPELY_VERSION}", "--no-deps",
                        "--only-binary=:all:", "--python-version", rb.CONTAINER_PYTHON, "--platform", "manylinux_2_17_x86_64",
                        "--platform", "manylinux2014_x86_64", "-d", str(work)], check=True)
        found = list(work.glob(f"shapely-{SHAPELY_VERSION}-*.whl"))
    return found[0]


def job_name(kind: str, pilot: str | None) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
    label = ""
    if pilot == "":
        label = "-pilot"
    elif pilot:
        names = pilot.split(",")
        label = f"-pilot-{names[0].lower().replace('_', '-')}" + (f"-and-{len(names) - 1}" if len(names) > 1 else "")
    return f"dams-2026-10-{kind}{label}-{stamp}"


def command_submit(kind: str, pilot: str | None, approved: bool) -> None:
    import shards  # tiles/shards.py, on the path roads/batch.py adds

    plan = make_plan(kind, pilot)
    if kind == "tiles" and not plan["pilot"] and wb.published(recipe_tiles_path()):
        raise SystemExit(f"{recipe_tiles_path()} exists: not overwritten")
    DATA.mkdir(parents=True, exist_ok=True)
    wheel = rb.duckdb_wheel(DATA)
    extra = shapely_wheel(DATA)
    name = job_name(kind, pilot)
    plan_name = f"{name}.plan.json"
    prefix = scratch()
    code = (*dict.fromkeys(CODE_FILES), *RECIPE_COPIES, extra.name)
    command = (f"python3 -c \"import zipfile; zipfile.ZipFile('/tmp/in/{extra.name}').extractall('/tmp/in/lib')\"\n"
               f"python3 /tmp/in/dams/batch.py run-{kind} --plan /tmp/in/{plan_name} --work /tmp/work\n")
    script = shards.bootstrap(prefix, wheel.name, code, plan_name) + command
    tasks = 1 if kind == "tiles" else len(plan["groups"])
    config = shards.job_spec(SHAPES[kind], script, tasks, rb.TASKS, gcs.BATCH_ENV)
    # Both jobs on the places Tippecanoe image: the records job imports water/tiles.py, which needs pmtiles.
    config["taskGroups"][0]["taskSpec"]["runnables"][0]["container"]["imageUri"] = rb.VECTOR_IMAGE
    copies = {}
    for relative in RECIPE_COPIES:
        source = ROOT / Path(relative).with_suffix(".yaml")
        copies[relative] = DATA / Path(relative).name
        copies[relative].write_text(json.dumps(wb.rules.load_recipe(source), default=str) + "\n")
    (DATA / "recipe.json").write_text(json.dumps(recipe(), default=str) + "\n")
    (DATA / plan_name).write_text(json.dumps(plan) + "\n")
    config_path = DATA / f"{name}.json"
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    if kind == "tiles":
        print(f"job {name}: 1 task, {len(plan['blocks'])} blocks, spot {SHAPES[kind]['machine']}, image {rb.VECTOR_IMAGE}")
        print(f"output: {tiles_dest(plan)}")
    else:
        sizes = [len(g) for g in plan["groups"]]
        print(f"job {name}: {len(sizes)} task(s), {sum(sizes)} blocks, {min(sizes)}–{max(sizes)} a task, "
              f"spot {SHAPES[kind]['machine']}")
        print(f"output: {gcs.gs_join(records_prefix(plan['pilot']), 'blocks/')}")
    print(f"config {config_path}")
    print(f"status: gcloud batch jobs describe {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"tasks:  gcloud batch tasks list --job={name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"cancel: gcloud batch jobs delete {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    if not approved:
        print("not submitted: pass --approved once the cost is approved")
        return
    if not wb.gdw_uploaded():
        raise SystemExit("no Global Dam Watch seed or natural lakes list in the bucket")
    if kind == "records" and not all(wb.published(gcs.gs_join(SOURCES, n)) for n in SOURCE_FILES):
        raise SystemExit(f"no prepared sources at {SOURCES}: run python dams/sources.py prepare --upload")
    for relative in dict.fromkeys(CODE_FILES):
        gcs.upload_with_gcloud(ROOT / relative, prefix + "code/" + relative)
    for relative, local in copies.items():
        gcs.upload_with_gcloud(local, prefix + "code/" + relative)
    for path in (DATA / "recipe.json", DATA / plan_name, wheel, extra):
        gcs.upload_with_gcloud(path, prefix + "code/" + path.name)
    gcs.gcloud(["batch", "jobs", "submit", name, f"--location={gcs.REGION}", f"--config={config_path}"])
    print(f"submitted {name}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("submit", "run-records", "run-tiles", "records", "merge"))
    parser.add_argument("kind", nargs="?", choices=("records", "tiles"))
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--work", type=Path, default=Path("/tmp/work"))
    parser.add_argument("--pilot", nargs="?", const="", help="blocks, for example 30S_030E,30S_020E; bare with tiles and merge")
    parser.add_argument("--approved", action="store_true")
    args = parser.parse_args()
    if args.command == "submit":
        if not args.kind:
            parser.error("submit needs records or tiles")
        if args.kind == "records" and args.pilot == "":
            parser.error("a records pilot names its blocks")
        command_submit(args.kind, args.pilot, args.approved)
    elif args.command == "run-records":
        run_records(json.loads(args.plan.read_text()), args.work)
    elif args.command == "run-tiles":
        run_tiles(json.loads(args.plan.read_text()), args.work)
    elif args.command == "merge":
        command_merge(args.pilot is not None)
    else:
        command_totals(args.pilot is not None)


if __name__ == "__main__":
    main()
