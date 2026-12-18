"""Checks for the corrections mask. They need GDAL and no network.

Run: python -m pytest tiles/test_corrections.py
"""
import json
import sys
from pathlib import Path

import numpy as np
import pytest
import yaml
from osgeo import gdal

sys.path.insert(0, str(Path(__file__).parent))

import compare_versions  # noqa: E402
import corrections  # noqa: E402
import global_cropland as gc  # noqa: E402
import pyramid  # noqa: E402
import updates  # noqa: E402
from test_global import write_cell  # noqa: E402

RECIPES = Path(__file__).resolve().parents[1] / "cookbook" / "recipes"
V3 = yaml.safe_load((RECIPES / "cropland-2024-v3.yaml").read_text())
V4 = yaml.safe_load(updates.current_recipes(RECIPES)[2024].read_text())  # the newest corrected version
TOP = 7


def square(west, south, east, north):
    ring = [[west, south], [east, south], [east, north], [west, north], [west, south]]
    return {"type": "MultiPolygon", "coordinates": [[ring]]}


def row(id="a", shape=None, years=(2023, 2024), action="remove"):
    return {"id": id, "years": list(years), "action": action, "geometry": shape or square(0.2, 0.2, 0.5, 0.5)}


def save(path: Path, rows) -> str:
    text = corrections.snapshot_text(rows)
    path.write_text(text)
    return corrections.sha256(text.encode())


def raster(path: Path, values) -> Path:
    """Cells of 0.1 degrees, with the top left corner at 0 E 1 N."""
    height, width = values.shape
    dataset = gdal.GetDriverByName("GTiff").Create(str(path), width, height, 1, gdal.GDT_Byte)
    dataset.SetGeoTransform((0, 0.1, 0, 1, 0, -0.1))
    dataset.SetProjection(corrections.wgs84().ExportToWkt())
    dataset.GetRasterBand(1).SetNoDataValue(255)
    dataset.GetRasterBand(1).WriteArray(values)
    dataset.FlushCache()
    return path


def read(path: Path):
    return gdal.Open(str(path)).ReadAsArray()


def masked(tmp_path, values, shape):
    source = raster(tmp_path / "in.tif", values)
    fixes = corrections.parse(corrections.snapshot_text([row(shape=shape)]))
    changed = corrections.apply_mask(source, tmp_path / "out.tif", fixes)
    assert np.array_equal(read(source), values), "the source is never written"
    return read(tmp_path / "out.tif"), changed


def test_cropland_is_cleared_inside_and_kept_outside(tmp_path):
    values = np.ones((10, 10), dtype=np.uint8)
    out, changed = masked(tmp_path, values, square(0.2, 0.2, 0.5, 0.5))
    expected = values.copy()
    expected[5:8, 2:5] = 0
    assert np.array_equal(out, expected)
    assert changed == 9


def test_a_pixel_on_the_edge_goes_by_its_centre(tmp_path):
    values = np.ones((10, 10), dtype=np.uint8)
    # The centres are at 0.05, 0.15, ... The west edge passes the centre at 0.25 and the east edge stops short of 0.55.
    out, _ = masked(tmp_path, values, square(0.26, 0.2, 0.54, 0.5))
    assert np.argwhere(out[6] == 0).ravel().tolist() == [3, 4]


def test_nodata_and_other_land_are_left_alone(tmp_path):
    values = np.ones((10, 10), dtype=np.uint8)
    values[5, 2], values[6, 3] = 255, 0
    out, changed = masked(tmp_path, values, square(0.2, 0.2, 0.5, 0.5))
    assert out[5, 2] == 255 and out[6, 3] == 0
    assert changed == 7


def test_a_correction_past_the_raster_edge_is_cut(tmp_path):
    out, changed = masked(tmp_path, np.ones((10, 10), dtype=np.uint8), square(-5, -5, 0.2, 0.2))
    assert changed == 4 and out[8:, :2].sum() == 0


def test_snapshot_text_does_not_depend_on_row_order_and_holds_no_note():
    one, two = row("a"), {**row("b"), "note": "private", "submitted_by": "someone"}
    text = corrections.snapshot_text([two, one])
    assert text == corrections.snapshot_text([one, two])
    assert "private" not in text and "someone" not in text


def test_the_snapshot_reads_approved_rows_only():
    assert "review_status = 'approved'" in corrections.SNAPSHOT_SQL


def test_load_keeps_the_year_and_checks_the_file(tmp_path):
    path = tmp_path / "s.geojson"
    digest = save(path, [row("a"), row("b", years=[2015])])
    assert [item.id for item in corrections.load(path, digest, 2024)] == ["a"]
    assert [item.id for item in corrections.load(path, digest, 2015)] == ["b"]
    with pytest.raises(SystemExit, match="SHA-256"):
        corrections.load(path, "0" * 64, 2024)


def test_an_action_the_mask_cannot_apply_stops_the_build(tmp_path):
    path = tmp_path / "s.geojson"
    digest = save(path, [row("a"), row("b", action="add", years=[2024])])
    with pytest.raises(SystemExit, match="add"):
        corrections.load(path, digest, 2024)
    assert corrections.load(path, digest, 2023)


def digest_of(recipe, shard, rows):
    fixes = corrections.parse(corrections.snapshot_text(rows))
    touching = corrections.touching(fixes, gc.shard_bounds(shard))
    return pyramid.config_digest(gc.config_of(recipe, gc.require_contract(recipe), touching))


def test_a_shard_digest_ignores_a_distant_correction():
    plan = {shard["id"]: shard for shard in gc.make_plan(V4)}
    shard = next(s for s in plan.values() if s["sources"] and gc.shard_bounds(s)[0] <= 25 < gc.shard_bounds(s)[2] and gc.shard_bounds(s)[1] <= -25 < gc.shard_bounds(s)[3])
    near, far = row("near", square(25, -25, 25.1, -24.9)), row("far", square(80, 25, 80.1, 25.1))
    assert digest_of(V4, shard, [near]) == digest_of(V4, shard, [near, far])
    assert digest_of(V4, shard, [near]) != digest_of(V4, shard, [far])
    later = {**V4, "id": "cropland-2024-v99"}
    assert digest_of(V4, shard, [near]) == digest_of(later, shard, [near]), "a later version keeps the shard"


def test_a_recipe_without_corrections_keeps_its_digest():
    config = gc.config_of(V3, gc.require_contract(V3))
    assert config["recipe"] == "cropland-2024-v3" and "corrections" not in config


def small(recipe: dict, sprout: Path, snapshot: Path | None, digest: str | None) -> dict:
    recipe = json.loads(json.dumps(recipe))
    recipe["tiles"].update(max_zoom=TOP, solid_zoom=TOP)
    recipe["sprout"]["tiles_path"] = str(sprout)
    if snapshot:
        recipe["corrections"] = {"path": str(snapshot), "sha256": digest}
    return recipe


@pytest.fixture(scope="module")
def versions(tmp_path_factory):
    """The same two cells, built as version 3 and as version 4 with one correction."""
    folder = tmp_path_factory.mktemp("versions")
    sprout = folder / "sprout"
    for seed, name in enumerate(["20S_020E", "20S_030E"]):
        write_cell(sprout, name, seed)
    snapshot = folder / "snapshot.geojson"
    digest = save(snapshot, [row("a", square(21, -28, 27, -22))])
    before, after = small(V3, sprout, None, None), small(V4, sprout, snapshot, digest)
    gc.command_local(before, str(sprout), folder / "v3", TOP, None)
    gc.command_local(after, str(sprout), folder / "v4", TOP, None)
    vrt = folder / "all.vrt"
    gdal.BuildVRT(str(vrt), [str(p) for p in sorted(sprout.glob("*.tif"))], srcNodata=255, VRTNodata=255).FlushCache()
    after["sprout"]["path"] = str(vrt)
    return folder, after, corrections.load(snapshot, digest, 2024)


def test_only_tiles_under_the_correction_change(versions):
    folder, _recipe, fixes = versions
    result = compare_versions.compare(folder / "v3/cropland.pmtiles", folder / "v4/cropland.pmtiles", fixes, gc.SHARD_ZOOM, TOP)
    assert result["problems"] == []
    assert result["tiles_changed"] > 0
    assert result["cropland_cells_before"] > 0 and result["cropland_cells_after"] == 0


def test_the_comparison_finds_a_change_no_correction_explains(versions):
    folder, _recipe, fixes = versions
    elsewhere = corrections.parse(corrections.snapshot_text([row("z", square(35, -29, 36, -28))]))
    result = compare_versions.compare(folder / "v3/cropland.pmtiles", folder / "v4/cropland.pmtiles", elsewhere, gc.SHARD_ZOOM, TOP)
    assert any("touch no correction" in problem for problem in result["problems"])


def test_the_sample_check_reads_the_sprout_through_the_mask(versions):
    folder, recipe, fixes = versions
    contract = gc.require_contract(recipe)
    plan = gc.make_plan(recipe, {"20S_020E", "20S_030E"})
    archive = folder / "v4/cropland.pmtiles"
    found = gc.verify_against_sprout(recipe, contract, archive, plan, 2, TOP, fixes=fixes, work=folder / "check")
    assert found["on_corrections"] == 1
    with pytest.raises(pyramid.MergeError, match="disagrees"):
        gc.verify_against_sprout(recipe, contract, folder / "v3/cropland.pmtiles", plan, 0, TOP, fixes=fixes, work=folder / "check")


def test_the_state_for_updates_is_kept(versions, tmp_path):
    folder, recipe, _fixes = versions
    recipe = json.loads(json.dumps(recipe))
    recipe["tiles"]["state_path"] = str(tmp_path / "state")
    (tmp_path / "state").mkdir()
    plan = gc.make_plan(recipe, {"20S_020E", "20S_030E"})
    scratch = str(folder / "v4/scratch")
    records = {shard["id"]: gc.read_json(gc.shard_paths(scratch, shard)[1]) for shard in plan}
    for shard in plan:
        if records[shard["id"]]["tiles"]:
            gc.copy(gc.root_path(scratch, shard), tmp_path / "work" / "shards" / f"{shard['id']}.root.npz")
    gc.save_state(recipe, plan, records, tmp_path / "work", scratch)
    names = {path.name for path in (tmp_path / "state").iterdir()}
    assert names == {f"{s['id']}.json" for s in plan} | {f"{s['id']}.root.npz" for s in plan if records[s["id"]]["tiles"]}
