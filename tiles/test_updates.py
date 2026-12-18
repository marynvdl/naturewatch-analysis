"""Checks for corrections updates. They need GDAL and no network.

Run: python -m pytest tiles/test_updates.py
"""
import json
import shutil
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).parent))

import corrections  # noqa: E402
import global_cropland as gc  # noqa: E402
import updates  # noqa: E402
import verify_v3  # noqa: E402
from test_corrections import TOP, row, save, small, square  # noqa: E402
from test_global import write_cell  # noqa: E402

CURRENT = updates.current_recipes()
LATEST = yaml.safe_load(CURRENT[2024].read_text())

BEFORE = [
    row("a", square(21, -28, 23, -26)),
    row("b", square(25, -24, 26, -23)),
    row("c", square(33, -27, 34, -26)),
    row("d", square(36, -22.5, 37, -21.5)),
]
AFTER = [
    row("a", square(21, -28, 23, -26)),  # unchanged
    row("c", square(33, -27, 34.5, -26)),  # new shape
    row("d", square(36, -22.5, 37, -21.5), years=(2023,)),  # leaves 2024
    row("e", square(38, -29, 39, -28)),  # added; b is withdrawn
]


def fixes(rows, year=None):
    parsed = corrections.parse(corrections.snapshot_text(rows))
    return parsed if year is None else updates.for_year(parsed, year)


def local_recipe(folder: Path, sprout: Path, snapshot: Path, digest: str, version: int) -> dict:
    recipe = small(LATEST, sprout, snapshot, digest)
    recipe["id"] = f"cropland-2024-v{version}"
    recipe["tiles"]["path"] = f"gs://nature-watch-tiles/cropland/2024/v{version}/cropland.pmtiles"
    recipe["tiles"]["state_path"] = str(folder / f"v{version}" / "state")
    return recipe


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """One build with the first snapshot, an update of it to the second, and a full build with the second."""
    folder = tmp_path_factory.mktemp("updates")
    sprout = folder / "sprout"
    for seed, name in enumerate(["20S_020E", "20S_030E"]):
        write_cell(sprout, name, seed)
    first, second = folder / "first.geojson", folder / "second.geojson"
    old = local_recipe(folder, sprout, first, save(first, BEFORE), 4)
    new = local_recipe(folder, sprout, second, save(second, AFTER), 5)
    gc.command_local(old, str(sprout), folder / "v4", TOP, None)
    stats = updates.local_update(old, new, str(sprout), folder / "update", TOP, None, folder / "v4" / "cropland.pmtiles")
    full = {**new, "tiles": {**new["tiles"], "state_path": str(folder / "full" / "state")}}
    gc.command_local(full, str(sprout), folder / "full", TOP, None)
    return folder, old, new, stats


def tiles_of(path: Path) -> dict[int, bytes]:
    ids, offsets, lengths, get_bytes, _header = verify_v3.read_table(path)
    return {int(i): get_bytes(int(o), int(n)) for i, o, n in zip(ids, offsets, lengths)}


def test_an_update_gives_the_tiles_of_a_full_build(built):
    folder, _old, _new, _stats = built
    updated, full = folder / "update" / "cropland.pmtiles", folder / "full" / "cropland.pmtiles"
    assert tiles_of(updated) == tiles_of(full)
    assert updated.read_bytes() == full.read_bytes(), "the same header and metadata too"


def test_an_update_rebuilds_only_the_shards_whose_corrections_changed(built):
    _folder, _old, _new, stats = built
    plan = gc.make_plan(LATEST, {"20S_020E", "20S_030E"})
    assert 0 < len(stats["picked"]) < len(plan)
    assert stats["picked"] == stats["rebuilt"]
    assert stats["compare"]["problems"] == []


def test_an_update_keeps_the_state_the_next_one_needs(built):
    folder, _old, new, _stats = built
    kept = {path.name: path.read_bytes() for path in Path(new["tiles"]["state_path"]).iterdir()}
    full = {path.name: path.read_bytes() for path in (folder / "full" / "state").iterdir()}
    assert kept.keys() == full.keys()
    for name in kept:
        if name.endswith(".json"):
            record, other = json.loads(kept[name]), json.loads(full[name])
            assert record["config"] == other["config"] and record["tiles_by_zoom"] == other["tiles_by_zoom"], name


def test_the_difference_names_each_kind_of_change():
    change = updates.difference(fixes(BEFORE), fixes(AFTER))
    assert change == {"added": ["e"], "withdrawn": ["b"], "shape": ["c"], "years": ["d"]}


def test_a_correction_that_leaves_a_year_changes_only_that_year():
    plan = gc.make_plan(LATEST)
    before = [row("x", square(36, -22.5, 37, -21.5), years=(2023, 2024))]
    after = [row("x", square(36, -22.5, 37, -21.5), years=(2024,))]
    recipe_2023 = {**LATEST, "year": 2023}
    assert updates.changed_shards(LATEST, plan, fixes(before), fixes(after)) == []
    assert len(updates.changed_shards(recipe_2023, plan, fixes(before), fixes(after))) >= 1


def test_a_distant_correction_changes_no_other_shard():
    plan = gc.make_plan(LATEST)
    picked = updates.changed_shards(LATEST, plan, [], fixes([row("x", square(31.5, -21.5, 31.6, -21.4))]))
    assert [plan[index]["id"] for index in picked] == ["5-18-17"]


BASE = [row(f"base-{k}", square(31.0 + k, -21.5, 31.2 + k, -21.3), years=range(2015, 2025)) for k in range(2)]


def write_tree(tmp_path: Path, rows) -> tuple[Path, Path]:
    """A copy of the current crop year recipes naming a local base snapshot, and a new snapshot under a dated folder."""
    base = tmp_path / "snapshots" / "2026-12-16" / "corrections.geojson"
    base.parent.mkdir(parents=True)
    sha = save(base, BASE)
    folder = tmp_path / "recipes"
    folder.mkdir()
    for path in CURRENT.values():
        (folder / path.name).write_text(path.read_text().replace(LATEST["corrections"]["sha256"], sha))
    snapshot = tmp_path / "snapshots" / "2026-12-20" / "corrections.geojson"
    snapshot.parent.mkdir()
    save(snapshot, rows)
    return folder, snapshot


def test_the_same_snapshot_is_nothing_to_update(tmp_path):
    folder, snapshot = write_tree(tmp_path, BASE)
    with pytest.raises(SystemExit, match="nothing to update"):
        updates.make_update(snapshot, folder, snapshots=tmp_path / "snapshots")


def test_a_snapshot_that_changes_no_shard_is_nothing_to_update(tmp_path):
    folder, snapshot = write_tree(tmp_path, [*BASE, row("sea", square(-30, -40, -29.9, -39.9), years=range(2015, 2025))])
    with pytest.raises(SystemExit, match="no shard"):
        updates.make_update(snapshot, folder, snapshots=tmp_path / "snapshots")


def test_an_add_correction_stops_the_update(tmp_path):
    folder, snapshot = write_tree(tmp_path, [*BASE, row(action="add")])
    with pytest.raises(SystemExit, match="remove only"):
        updates.make_update(snapshot, folder, snapshots=tmp_path / "snapshots")


def test_the_next_recipes_change_only_the_version_fields(tmp_path):
    version = updates.version_of_path(CURRENT[2024])
    facts = {"date": "2026-12-20", "sha256": "f" * 64, "count": 104,
             "path": "gs://nature-watch-bucket/corrections/cropland/2026-12-20/corrections.geojson"}
    for year, path in CURRENT.items():
        text = updates.next_recipe_text(path.read_text(), year, version, facts)
        recipe = yaml.safe_load(text)
        assert recipe["id"] == f"cropland-{year}-v{version + 1}"
        assert recipe["tiles"]["path"] == f"gs://nature-watch-tiles/cropland/{year}/v{version + 1}/cropland.pmtiles"
        assert recipe["tiles"]["state_path"] == f"gs://nature-watch-bucket/tiles/cropland/{year}/v{version + 1}/"
        assert recipe["corrections"] == {"path": facts["path"], "sha256": facts["sha256"]}
        assert "20 December 2026: 104 areas" in text
        assert f"v{version}/" not in text.split("sprout:")[0] + text.split("corrections:")[1]


def test_an_update_plan_renames_every_year(tmp_path):
    added = row("new", square(31.5, -21.5, 31.6, -21.4), years=range(2015, 2025))
    folder, snapshot = write_tree(tmp_path, [*BASE, added])
    version = updates.version_of_path(CURRENT[2024])
    plan = updates.make_update(snapshot, folder, snapshots=tmp_path / "snapshots")
    assert plan["difference"]["added"] == ["new"] and not plan["difference"]["withdrawn"]
    assert plan["to"] == version + 1
    assert len(plan["pairs"]) == len(updates.YEARS), "one new correction near one shard, in every year"
    updates.write_recipes(plan, folder, git=False)
    renamed = updates.current_recipes(folder)
    assert {path.name for path in renamed.values()} == {f"cropland-{y}-v{version + 1}.yaml" for y in updates.YEARS}


def test_recipes_at_mixed_versions_are_refused(tmp_path):
    folder, _snapshot = write_tree(tmp_path, BASE)
    path = folder / CURRENT[2015].name
    path.rename(folder / CURRENT[2015].name.replace(f"-v{updates.version_of_path(path)}", "-v9"))
    with pytest.raises(SystemExit, match="different versions"):
        updates.current_recipes(folder)


def test_the_update_jobs_run_beside_the_tiles_and_wait_for_approval(tmp_path, monkeypatch, capsys):
    added = row("new", square(31.5, -21.5, 31.6, -21.4), years=range(2015, 2025))
    folder, snapshot = write_tree(tmp_path, [*BASE, added])
    plan = updates.make_update(snapshot, folder, snapshots=tmp_path / "snapshots")
    updates.write_recipes(plan, folder, git=False)
    work = tmp_path / "work"
    work.mkdir()
    (work / "update.json").write_text(json.dumps(plan))
    monkeypatch.setattr(updates, "update_folder", lambda version: work)
    monkeypatch.setattr(updates, "current_recipes", lambda: {y: folder / plan["years"][str(y)]["to"] for y in updates.YEARS})
    monkeypatch.setattr(gc, "pmtiles_wheel", lambda path: "pmtiles-0-py3-none-any.whl")
    monkeypatch.setattr(updates.cropland, "gcloud", lambda args: pytest.fail("submitted without approval"))
    for merge, tasks in ((False, 10), (True, 10)):
        updates.command_update_submit(plan["to"], merge, approved=False)
        name = f"tiles-cropland-update-v{plan['to']}-{'merge' if merge else 'shards'}"
        config = json.loads((work / f"{name}.json").read_text())
        group = config["taskGroups"][0]
        assert config["allocationPolicy"]["location"]["allowedLocations"] == ["regions/europe-west4"]
        assert int(group["taskCount"]) == tasks
        script = group["taskSpec"]["runnables"][0]["container"]["commands"][1]
        assert ("update-merge" if merge else "update-shard") in script and "batch.json" in script
    batch = json.loads((work / "batch.json").read_text())
    assert batch["pairs"] == plan["pairs"] and sorted(batch["recipes"]) == [str(y) for y in updates.YEARS]
    assert "not submitted" in capsys.readouterr().out
