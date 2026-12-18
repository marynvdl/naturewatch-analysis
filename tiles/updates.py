"""Corrections updates of the cropland tiles: a new snapshot reaches every year by rebuilding only the shards it touches.

  python tiles/global_cropland.py update --snapshot data/corrections/cropland/<date>/corrections.geojson
  python tiles/global_cropland.py update-submit --to N [--merge] [--approved]
  python tiles/global_cropland.py update-local ...                 (the local proof, see tiles/README.md)

`update` compares the snapshot with the one the current recipes name, picks the shards per year whose corrections
changed, renames the ten recipes to the next version and writes the plan to data/tiles/cropland-update-vN/.
Nothing billable runs. `update-submit` sends the plan's shard job, then with --merge one merge per year, only with
--approved. The routine is in tiles/README.md.
"""
from __future__ import annotations

import copy
import json
import re
import subprocess
import time
import urllib.request
from datetime import date
from pathlib import Path
from typing import Iterator

import numpy as np
import yaml

import corrections
import cropland
import global_cropland as gc
import pyramid
import verify_v3

ROOT = Path(__file__).resolve().parents[1]
RECIPES = ROOT / "cookbook" / "recipes"
YEARS = tuple(range(2015, 2025))
FIRST_CORRECTED_VERSION = 4
UPDATE_REGION = "europe-west4"  # beside nature-watch-tiles, so the archives move within one region
SCRATCH_ROOT = "gs://nature-watch-bucket/scratch/tiles/"
MERGE_PARALLELISM = 2
# For the printed estimate. Spot e2-standard-2 cost $0.049 a machine-hour all-in in the task 02 bill; e2-standard-4
# is twice that. A corrected shard took up to 481 s in task 01, and an update merge streams one 3.2 GiB archive.
SHARD_HOURS, SHARD_RATE = 0.15, 0.049
MERGE_HOURS, MERGE_RATE = 0.25, 0.098
STATE_GIB, TRANSFER_RATE = 0.04, 0.02


# ---- recipes -----------------------------------------------------------------------


def current_recipes(folder: Path = RECIPES) -> dict[int, Path]:
    """The recipe of each crop year at the newest corrected version. Every year must be at the same version."""
    found: dict[int, dict[int, Path]] = {}
    for path in folder.glob("cropland-*-v*.yaml"):
        match = re.fullmatch(r"cropland-(\d{4})-v(\d+)\.yaml", path.name)
        if match and int(match[1]) in YEARS and int(match[2]) >= FIRST_CORRECTED_VERSION:
            found.setdefault(int(match[1]), {})[int(match[2])] = path
    missing = [year for year in YEARS if year not in found]
    if missing:
        raise SystemExit(f"no corrected recipe for {', '.join(map(str, missing))}")
    chosen = {year: versions[max(versions)] for year, versions in found.items()}
    numbers = {version_of_path(path) for path in chosen.values()}
    if len(numbers) != 1:
        raise SystemExit(f"the crop year recipes are at different versions: {sorted(numbers)}")
    return dict(sorted(chosen.items()))


def version_of_path(path: Path) -> int:
    return int(re.search(r"-v(\d+)\.yaml$", path.name)[1])


def long_date(day: str) -> str:
    value = date.fromisoformat(day)
    return f"{value.day} {value.strftime('%B')} {value.year}"


def next_recipe_text(text: str, year: int, version: int, snapshot: dict) -> str:
    """The recipe of the next version: id, tiles path, state path and corrections block change, nothing else."""
    new = version + 1
    replacements = [
        (rf"^id: cropland-{year}-v{version}$", f"id: cropland-{year}-v{new}"),
        (rf"(nature-watch-tiles/cropland/{year})/v{version}/", rf"\1/v{new}/"),
        (rf"(nature-watch-bucket/tiles/cropland/{year})/v{version}/", rf"\1/v{new}/"),
        (r"(?m)^(  path: gs://nature-watch-bucket/corrections/cropland/)[^\n]+$", rf"\g<1>{snapshot['date']}/corrections.geojson"),
        (r"(?m)^(  sha256: )[0-9a-f]{64}$", rf"\g<1>{snapshot['sha256']}"),
        (
            r"(?m)^(  # Approved `cropland` corrections from the app database on )[^:]+: \d+ areas, all `remove`\.$",
            rf"\g<1>{long_date(snapshot['date'])}: {snapshot['count']} areas, all `remove`.",
        ),
        # The header names the version and where it was made.
        (rf"tiles version {version}\b", f"tiles version {new}"),
        (rf"the version {version} tiles", f"the version {new} tiles"),
        (rf"cropland-2024-v{version}\b", f"cropland-2024-v{new}"),
        (r"\((?:Crop Years task \d+|corrections update of [^)]+)\)", f"(corrections update of {long_date(snapshot['date'])})"),
    ]
    out = text
    for pattern, value in replacements:
        out, count = re.subn(pattern, value, out, flags=re.M)
        if count == 0 and not pattern.startswith((r"tiles version", r"the version", r"cropland-2024")):
            raise SystemExit(f"cropland-{year}-v{version}.yaml: no line matches {pattern}")
    before, after = yaml.safe_load(text), yaml.safe_load(out)
    expected = copy.deepcopy(before)
    expected["id"] = f"cropland-{year}-v{new}"
    expected["tiles"]["path"] = before["tiles"]["path"].replace(f"/v{version}/", f"/v{new}/")
    expected["tiles"]["state_path"] = before["tiles"]["state_path"].replace(f"/v{version}/", f"/v{new}/")
    expected["corrections"] = {"path": snapshot["path"], "sha256": snapshot["sha256"]}
    if after != expected:
        raise SystemExit(f"cropland-{year}-v{new}.yaml would change more than the version fields")
    return out


# ---- what changed -------------------------------------------------------------------


def read_snapshot(path: Path) -> list[corrections.Correction]:
    fixes = corrections.parse(path.read_text())
    other = sorted({item.action for item in fixes} - {"remove"})
    if other:
        raise SystemExit(f"the mask applies remove only, and the snapshot has {', '.join(other)}")
    return fixes


def difference(old: list[corrections.Correction], new: list[corrections.Correction]) -> dict[str, list[str]]:
    """Ids added, withdrawn, with a new shape or action, and with new years."""
    before, after = {item.id: item for item in old}, {item.id: item for item in new}
    both = sorted(before.keys() & after.keys())
    return {
        "added": sorted(after.keys() - before.keys()),
        "withdrawn": sorted(before.keys() - after.keys()),
        "shape": [key for key in both if before[key].digest != after[key].digest],
        "years": [key for key in both if before[key].years != after[key].years],
    }


def for_year(fixes: list[corrections.Correction], year: int) -> list[corrections.Correction]:
    return [item for item in fixes if year in item.years]


def shard_digest(recipe: dict, contract: dict, shard: dict, fixes: list[corrections.Correction], top: int) -> str:
    """The digest `run_shard` gives the shard under these corrections of the recipe's year."""
    touching = corrections.touching(fixes, gc.shard_bounds(shard))
    return pyramid.config_digest({**gc.config_of(recipe, contract, touching), "max_zoom": top})


def changed_shards(
    recipe: dict, plan: list[dict], old: list[corrections.Correction], new: list[corrections.Correction], top: int | None = None
) -> list[int]:
    """Plan indices of the shards of the recipe's year whose digest differs between the two snapshots."""
    contract = gc.require_contract(recipe)
    top = top or contract["max_zoom"]
    year = int(recipe["year"])
    before, after = for_year(old, year), for_year(new, year)
    return [
        index for index, shard in enumerate(plan)
        if shard_digest(recipe, contract, shard, before, top) != shard_digest(recipe, contract, shard, after, top)
    ]


# ---- the plan -------------------------------------------------------------------------


def snapshot_facts(path: Path, fixes: list[corrections.Correction]) -> dict:
    day = path.parent.name
    try:
        date.fromisoformat(day)
    except ValueError:
        raise SystemExit(f"keep the snapshot at data/corrections/cropland/<YYYY-MM-DD>/corrections.geojson, not {path}") from None
    return {
        "local": str(path),
        "date": day,
        "path": f"gs://nature-watch-bucket/corrections/cropland/{day}/corrections.geojson",
        "sha256": corrections.sha256(path.read_bytes()),
        "count": len(fixes),
    }


SNAPSHOTS = ROOT / "data" / "corrections" / "cropland"


def previous_snapshot(block: dict, work: Path, snapshots: Path = SNAPSHOTS) -> Path:
    """A local copy of the snapshot the current recipes name: a file under data/corrections, or a download."""
    for path in sorted(snapshots.glob("*/corrections.geojson")):
        if corrections.sha256(path.read_bytes()) == block["sha256"]:
            return path
    local = work / "previous.geojson"
    gc.copy(block["path"], local)
    if corrections.sha256(local.read_bytes()) != block["sha256"]:
        raise SystemExit(f"{block['path']} does not match the SHA-256 the recipes name")
    return local


def estimate(shards: int, years: int) -> dict:
    shard_cost = shards * SHARD_HOURS * SHARD_RATE
    merge_cost = years * MERGE_HOURS * MERGE_RATE
    transfer = years * 2 * STATE_GIB * TRANSFER_RATE
    return {
        "shard_tasks": shards, "merges": years,
        "shards_usd": round(shard_cost, 2), "merges_usd": round(merge_cost, 2), "transfers_usd": round(transfer, 2),
        "total_usd": round(shard_cost + merge_cost + transfer, 2),
    }


def make_update(snapshot_path: Path, folder: Path = RECIPES, top: int | None = None, snapshots: Path = SNAPSHOTS) -> dict:
    """Everything an update needs, without writing anything. Stops when there is nothing to update."""
    current = current_recipes(folder)
    version = version_of_path(next(iter(current.values())))
    recipes = {year: cropland.load_recipe(path) for year, path in current.items()}
    blocks = {json.dumps(recipe["corrections"], sort_keys=True) for recipe in recipes.values()}
    if len(blocks) != 1:
        raise SystemExit("the current recipes name different snapshots")
    block = recipes[YEARS[-1]]["corrections"]
    new = read_snapshot(snapshot_path)
    facts = snapshot_facts(snapshot_path, new)
    if facts["sha256"] == block["sha256"]:
        raise SystemExit("nothing to update: the snapshot is the one the recipes already name")
    work = ROOT / "data" / "tiles" / f"cropland-update-v{version + 1}"
    old = read_snapshot(previous_snapshot(block, work, snapshots))
    years: dict[str, dict] = {}
    pairs = []
    for year, recipe in recipes.items():
        plan = gc.make_plan(recipe)
        picked = changed_shards(recipe, plan, old, new, top)
        text = next_recipe_text(current[year].read_text(), year, version, facts)
        years[str(year)] = {
            "from": current[year].name,
            "to": f"cropland-{year}-v{version + 1}.yaml",
            "old": recipe,
            "new": yaml.safe_load(text),
            "text": text,
            "rebuild": [plan[index]["id"] for index in picked],
        }
        pairs.extend([year, index] for index in picked)
    if not pairs:
        raise SystemExit("nothing to update: no shard of any year has new corrections")
    return {
        "from": version, "to": version + 1, "snapshot": facts, "difference": difference(old, new),
        "years": years, "pairs": pairs, "estimate": estimate(len(pairs), len(years)),
    }


def write_recipes(update: dict, folder: Path = RECIPES, git: bool = True) -> None:
    for item in update["years"].values():
        old, new = folder / item["from"], folder / item["to"]
        if git:
            subprocess.run(["git", "mv", str(old), str(new)], cwd=ROOT, check=True)
        else:
            old.rename(new)
        new.write_text(item["text"])


def update_folder(version: int) -> Path:
    return ROOT / "data" / "tiles" / f"cropland-update-v{version}"


def scratch_for(version: int) -> str:
    return f"{SCRATCH_ROOT}cropland-update-v{version}/"


def command_update(snapshot_path: Path) -> dict:
    update = make_update(snapshot_path)
    folder = update_folder(update["to"])
    folder.mkdir(parents=True, exist_ok=True)
    write_recipes(update)
    (folder / "update.json").write_text(json.dumps(update, indent=2) + "\n")
    change = update["difference"]
    print(f"snapshot {update['snapshot']['date']}: {update['snapshot']['count']} corrections, sha256 {update['snapshot']['sha256']}")
    print(
        f"added {len(change['added'])}, withdrawn {len(change['withdrawn'])}, new shape {len(change['shape'])}, "
        f"new years {len(change['years'])}"
    )
    for year, item in update["years"].items():
        print(f"{year}: rebuild {len(item['rebuild'])} shards {', '.join(item['rebuild'])}")
    print(f"recipes renamed to version {update['to']}; plan {folder / 'update.json'}")
    print("expected cost " + json.dumps(update["estimate"]))
    print(f"next, after approval: python tiles/global_cropland.py update-submit --to {update['to']} --approved")
    return update


# ---- Batch ------------------------------------------------------------------------------


def load_update(version: int) -> dict:
    path = update_folder(version) / "update.json"
    if not path.exists():
        raise SystemExit(f"no plan at {path}. Run update --snapshot first")
    update = json.loads(path.read_text())
    on_disk = current_recipes()
    for year, item in update["years"].items():
        found = json.loads(json.dumps(cropland.load_recipe(on_disk[int(year)])))  # as the plan file holds it
        if on_disk[int(year)].name != item["to"] or found != item["new"]:
            raise SystemExit(f"{item['to']} on disk is not the recipe in the plan")
    return update


def command_update_submit(version: int, merge: bool, approved: bool) -> None:
    update = load_update(version)
    prefix = scratch_for(version)
    folder = update_folder(version)
    wheel = gc.pmtiles_wheel(folder)
    batch_plan = {"pairs": update["pairs"], "recipes": {year: item["new"] for year, item in update["years"].items()},
                  "previous": {year: item["old"] for year, item in update["years"].items()}}
    (folder / "batch.json").write_text(json.dumps(batch_plan) + "\n")
    if merge:
        command = f"python3 /tmp/in/global_cropland.py update-merge --batch /tmp/in/batch.json --work /tmp/work --scratch {prefix}"
        shape = {**gc.MERGE_SHAPE, "parallelism": MERGE_PARALLELISM}
        config = gc.batch_job(prefix, shape, command, len(update["years"]), wheel, "merge", UPDATE_REGION, "batch.json")
        name = f"tiles-cropland-update-v{version}-merge"
    else:
        command = f"python3 /tmp/in/global_cropland.py update-shard --batch /tmp/in/batch.json --work /tmp/work --scratch {prefix}"
        tasks = len(update["pairs"])
        shape = {**gc.SHARD_SHAPE, "parallelism": min(gc.SHARD_SHAPE["parallelism"], tasks)}
        config = gc.batch_job(prefix, shape, command, tasks, wheel, "shards", UPDATE_REGION, "batch.json")
        name = f"tiles-cropland-update-v{version}-shards"
    config_path = folder / f"{name}.json"
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    where = f"--location={UPDATE_REGION} --project={cropland.PROJECT}"
    print(f"job {name}: {config['taskGroups'][0]['taskCount']} task(s), parallelism {config['taskGroups'][0]['parallelism']}")
    print(f"config {config_path}")
    print(f"status: gcloud batch jobs describe {name} {where}")
    print(f"tasks:  gcloud batch tasks list --job={name} {where}")
    print(f"cancel: gcloud batch jobs delete {name} {where}")
    if not approved:
        print("not submitted: the expected cost is not approved (pass --approved after approval)")
        return
    snapshot = update["snapshot"]
    if not gc.exists(snapshot["path"]):
        cropland.upload_with_gcloud(Path(snapshot["local"]), snapshot["path"])
    for file_name in gc.CODE_FILES:
        cropland.upload_with_gcloud(Path(__file__).resolve().parent / file_name, prefix + "code/" + file_name)
    cropland.upload_with_gcloud(folder / "batch.json", prefix + "code/batch.json")
    cropland.upload_with_gcloud(folder / wheel, prefix + "code/" + wheel)
    cropland.gcloud(["batch", "jobs", "submit", name, f"--location={UPDATE_REGION}", f"--config={config_path}"])
    print(f"submitted {name}", flush=True)


def year_scratch(scratch: str, year: int | str) -> str:
    return scratch.rstrip("/") + f"/{year}/"


def run_update_shard(batch: dict, index: int, work: Path, scratch: str) -> dict:
    year, shard_index = batch["pairs"][index]
    recipe = batch["recipes"][str(year)]
    return gc.run_shard(recipe, shard_index, work, year_scratch(scratch, year), None)


# ---- the update merge ---------------------------------------------------------------------


def kept_stream(table: tuple, shard: dict, shard_zoom: int, top: int) -> Iterator[tuple[tuple[int, int, int], bytes]]:
    """The tiles of one shard, zoom by zoom, read from a published archive. Under a tile, ids are consecutive."""
    ids, offsets, lengths, get_bytes = table
    first = pyramid.zxy_to_tileid(shard_zoom, shard["x"], shard["y"]) - (4**shard_zoom - 1) // 3
    for zoom in range(shard_zoom, top + 1):
        span = 4 ** (zoom - shard_zoom)
        start = (4**zoom - 1) // 3 + first * span
        low, high = np.searchsorted(ids, [start, start + span])
        for k in range(int(low), int(high)):
            yield pyramid.tileid_to_zxy(int(ids[k])), get_bytes(int(offsets[k]), int(lengths[k]))


def metadata_token() -> str | None:
    return gc.metadata_token()


def server_copy(source: str, dest: str) -> None:
    """Copy an object inside Cloud Storage without moving its bytes through this machine, when on Batch."""
    token = metadata_token() if source.startswith("gs://") and dest.startswith("gs://") else None
    if token is None:
        gc.copy(source, dest)
        return
    sb, so = source.removeprefix("gs://").split("/", 1)
    db, do = dest.removeprefix("gs://").split("/", 1)
    quote = lambda text: urllib.request.quote(text, safe="")  # noqa: E731
    url = f"https://storage.googleapis.com/storage/v1/b/{sb}/o/{quote(so)}/rewriteTo/b/{db}/o/{quote(do)}"
    rewrite = None
    while True:
        request = urllib.request.Request(
            url + (f"?rewriteToken={quote(rewrite)}" if rewrite else ""), data=b"{}", method="POST",
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        )
        answer = json.load(urllib.request.urlopen(request))
        if answer.get("done"):
            return
        rewrite = answer["rewriteToken"]


def run_update_merge(
    old_recipe: dict, recipe: dict, work: Path, scratch: str, dest: str | None = None, plan: list[dict] | None = None,
    top_zoom: int | None = None, publish: bool = True, keep_scratch: bool = False, previous_archive: str | None = None,
) -> dict:
    """The next version of one year: unchanged shards from the published archive, rebuilt shards from scratch.

    Zooms 0 to 4 are remade from the kept roots. The comparison with the published archive must pass first.
    """
    contract = gc.require_contract(recipe)
    top = top_zoom or contract["max_zoom"]
    plan = plan if plan is not None else gc.make_plan(recipe)
    dest = dest or recipe["tiles"]["path"]
    started = time.perf_counter()
    if publish and gc.exists(dest):
        raise SystemExit(f"{dest} already exists. Remove it on purpose before merging again.")
    fixes = gc.load_corrections(recipe, work / "new")
    previous_fixes = gc.load_corrections(old_recipe, work / "old")
    old_state = old_recipe["tiles"]["state_path"].rstrip("/") + "/"
    shards = work / "shards"

    records: dict[str, dict] = {}
    sources: dict[str, object] = {}
    rebuilt, problems = [], []
    previous = work / "previous.pmtiles"
    gc.copy(previous_archive or old_recipe["tiles"]["path"], previous)
    ids, offsets, lengths, get_bytes, _header = verify_v3.read_table(previous)
    table = (ids, offsets, lengths, get_bytes)
    ops = gc.layer(contract, "")
    roots: dict[tuple[int, int], object] = {}
    for shard in plan:
        digest = shard_digest(recipe, contract, shard, fixes, top)
        kept = gc.read_json(old_state + shard["id"] + ".json")
        if kept and kept.get("config") == digest:
            record, root = kept, old_state + shard["id"] + ".root.npz"
            sources[shard["id"]] = kept_stream(table, shard, gc.SHARD_ZOOM, top) if kept["tiles"] else None
        else:
            file_path, record_path = gc.shard_paths(scratch, shard)
            record = gc.read_json(record_path)
            if not record or record.get("config") != digest or (record["tiles"] and gc.size_of(file_path) != record["bytes"]):
                problems.append(shard["id"])
                continue
            rebuilt.append(shard["id"])
            root = gc.root_path(scratch, shard)
            if record["tiles"]:
                local = shards / f"{shard['id']}.pmtiles"
                gc.copy(file_path, local)
                sources[shard["id"]] = local
            else:
                sources[shard["id"]] = None
        records[shard["id"]] = record
        if record["tiles"]:
            local_root = shards / f"{shard['id']}.root.npz"
            gc.copy(root, local_root)
            roots[(shard["x"], shard["y"])] = gc.load_root(local_root)
    if problems:
        raise SystemExit(f"{len(problems)} shards are neither kept nor rebuilt for this snapshot: {', '.join(problems[:12])}")
    fetched = time.perf_counter()

    upper = pyramid.upper_levels(roots, gc.SHARD_ZOOM, ops["reduce"], ops["encode"])
    bounds = gc.union([gc.cell_bounds(name) for shard in plan for name in shard["sources"]])
    archive = work / "cropland.pmtiles"
    stream = pyramid.merge_entries(plan, sources, records, gc.SHARD_ZOOM, top, upper)
    stats = pyramid.write_archive(
        stream, archive, pyramid.archive_header(bounds, contract["min_zoom"], top), gc.archive_metadata(recipe, contract)
    )
    expected = len(upper) + sum(record["tiles"] for record in records.values())
    if stats["tiles"] != expected:
        raise pyramid.MergeError(f"wrote {stats['tiles']} tiles, shards and upper zooms give {expected}")
    built = time.perf_counter()

    import compare_versions

    stats["compare"] = compare_versions.compare(
        previous, archive, fixes, gc.SHARD_ZOOM, contract["solid_zoom"], explained=fixes + previous_fixes
    )
    print("compare " + json.dumps(stats["compare"]), flush=True)
    if stats["compare"]["problems"]:
        raise pyramid.MergeError("not published: " + "; ".join(stats["compare"]["problems"]))
    stats.update(year=int(recipe["year"]), shards=len(plan), rebuilt=rebuilt, upper_tiles=len(upper))
    if publish:
        gc.upload_archive(archive, dest)
        gc.set_cache_control(dest, gc.CACHE_CONTROL_SHARE)
        if dest.startswith("gs://nature-watch-tiles/"):
            stats["range_check"] = gc.check_range(dest)
        stats["cache_control"] = gc.CACHE_CONTROL_SHARE
    else:
        gc.copy(archive, dest)
    state = recipe["tiles"]["state_path"].rstrip("/") + "/"
    for shard in plan:
        name = shard["id"]
        if name in rebuilt:
            gc.copy(gc.shard_paths(scratch, shard)[1], state + name + ".json")
            if records[name]["tiles"]:
                gc.copy(shards / f"{name}.root.npz", state + name + ".root.npz")
        else:
            server_copy(old_state + name + ".json", state + name + ".json")
            if records[name]["tiles"]:
                server_copy(old_state + name + ".root.npz", state + name + ".root.npz")
    if not keep_scratch:
        gc.delete_prefix(scratch.rstrip("/") + "/shards")
    previous.unlink()
    stats["merge_wall_seconds"] = round(time.perf_counter() - started, 1)
    stats["fetch_seconds"] = round(fetched - started, 1)
    stats["build_seconds"] = round(built - fetched, 1)
    stats["peak_memory_bytes"] = cropland.peak_memory_bytes()
    print("update merge " + json.dumps(stats), flush=True)
    return stats


def run_update_merge_task(batch: dict, index: int, work: Path, scratch: str) -> dict:
    year = sorted(batch["recipes"])[index]
    return run_update_merge(batch["previous"][year], batch["recipes"][year], work, year_scratch(scratch, year))


# ---- the local proof ---------------------------------------------------------------------


def local_update(
    old_recipe: dict, recipe: dict, sources: str, work: Path, top_zoom: int, only: set[str] | None, previous_archive: Path
) -> dict:
    """An update of a local build: rebuild the changed shards, then merge against the earlier archive and state.

    previous_archive is the earlier local build. Both recipes name a local tiles.state_path. The result is
    work/cropland.pmtiles.
    """
    present = {path.stem for path in Path(sources).glob("*.tif")}
    plan = gc.make_plan(recipe, present if only is None else present & only)
    old = gc.load_corrections(old_recipe, work / "old")
    new = gc.load_corrections(recipe, work / "new")
    picked = changed_shards(recipe, plan, old, new, top_zoom)
    scratch = str(work / "scratch")
    for index in picked:
        gc.run_shard(recipe, index, work / "tmp", scratch, sources, plan, top_zoom, fixes=new)
    stats = run_update_merge(
        old_recipe, recipe, work / "merge", scratch, str(work / "cropland.pmtiles"), plan=plan, top_zoom=top_zoom,
        publish=False, keep_scratch=True, previous_archive=str(previous_archive),
    )
    stats["picked"] = [plan[index]["id"] for index in picked]
    return stats
