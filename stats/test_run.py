"""Checks for the ledger run. Synthetic rasters and shapes, GDAL and exactextract, and no network.

Run: python -m pytest stats/test_run.py
"""
import importlib.util
import json
import re
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pytest
from osgeo import gdal
from shapely import affinity
from shapely.geometry import MultiPolygon, Polygon, box

_spec = importlib.util.spec_from_file_location("stats_run", Path(__file__).parent / "run.py")
run = importlib.util.module_from_spec(_spec)
sys.modules["stats_run"] = run
_spec.loader.exec_module(run)
ledger = run.ledger
tallies = run.tallies
PIXEL = ledger.PIXEL
MIGRATION = run.ROOT.parent / "naturewatch-app" / "supabase" / "migrations" / "20261220110000_ledger_stats.sql"

THREE = ledger.Column(
    "test-v1", {"v": ("unused", 1)},
    (("valid", lambda x: x["v"] != 255), ("one", lambda x: x["v"] == 1), ("two", lambda x: x["v"] == 2)),
)
SHARE = ledger.Column(
    "share-v1", {"v": ("unused", 1)},
    (("built", lambda x: np.where(x["v"] == 255, 0.0, x["v"] / 250.0)),),
)


def write_tif(path: Path, west: float, north: float, values: np.ndarray) -> Path:
    rows, cols = values.shape
    ds = gdal.GetDriverByName("GTiff").Create(str(path), cols, rows, 1, gdal.GDT_Byte)
    ds.SetGeoTransform((west, PIXEL, 0, north, 0, -PIXEL))
    ds.SetProjection(ledger.corrections.wgs84().ExportToWkt())
    ds.GetRasterBand(1).WriteArray(values)
    ds.FlushCache()
    return path


def odd_shape(bounds):
    west, south, east, north = bounds
    outer = Polygon([(west + 0.013, south + 0.021), (east - 0.031, south + 0.007), (east - 0.002, north - 0.06),
                     (west + 0.09, north - 0.0017), (west + 0.004, north - 0.05)])
    hole = affinity.scale(outer, 0.3, 0.3)
    part = Polygon(outer.exterior.coords, [hole.exterior.coords])
    island = box(east - 0.03, north - 0.03, east - 0.0123, north - 0.0071)
    return MultiPolygon([part.difference(island.buffer(0.001)), island])


@pytest.fixture
def area(tmp_path):
    """0.2 x 0.2 degrees at 31.0-31.2 E, 24.8-25.0 S, inside block E030S30."""
    west, north = 31.0, -24.8
    rng = np.random.default_rng(3)
    values = rng.choice(np.array([0, 1, 2, 255], dtype=np.uint8), size=(800, 800), p=[0.5, 0.3, 0.15, 0.05])
    path = write_tif(tmp_path / "v.tif", west, north, values)
    bounds = (west, north - 0.2, west + 0.2, north)
    return {c.id: ledger.Reader(c, {"v": path}) for c in (THREE, SHARE)}, bounds


def cell_reader(tallied):
    values, row0, col0 = tallied

    def read(r0, c0, rows, cols):
        return values[:, r0 - row0:r0 - row0 + rows, c0 - col0:c0 - col0 + cols]

    return read


def test_one_rim_coverage_for_every_column_equals_the_ledger_count(area):
    readers, bounds = area
    shape = odd_shape(bounds)
    tallied = {cid: ledger.tally(r, run.K) for cid, r in readers.items()}
    cells = {cid: cell_reader(t) for cid, t in tallied.items()}
    cov, sums = run.count_boundary(shape, [THREE, SHARE], readers, cells)
    assert len(cov.interior) and len(cov.rim)
    for cid, reader in readers.items():
        want, _pixels = ledger.ledger_count(reader, tallied[cid], cov)
        np.testing.assert_allclose(sums[cid], want, rtol=1e-12, atol=1e-12)
        np.testing.assert_allclose(sums[cid], ledger.direct_count(reader, shape), rtol=1e-9, atol=1e-9)


def test_rim_windows_stay_within_ten_cells(area):
    _readers, bounds = area
    cov = ledger.cover(odd_shape(bounds), run.K)
    windows = run.rim_windows(cov)
    assert len(windows) > 1
    for w in windows:
        assert w.rows <= run.SUB_CELLS * run.K and w.cols <= run.SUB_CELLS * run.K
        assert w.row0 % run.K == 0 and w.col0 % run.K == 0


def test_a_failed_boundary_is_an_issue_and_the_others_are_counted(area):
    readers, bounds = area
    tallied = {cid: ledger.tally(r, run.K) for cid, r in readers.items()}
    cells = {cid: cell_reader(t) for cid, t in tallied.items()}
    west, south, east, north = bounds
    good = box(west + 0.05, south + 0.05, west + 0.1234, south + 0.0987)
    outside = box(east + 1, south, east + 1.05, south + 0.05)  # no pixels there: the read fails
    shapes = [("a", good), ("b", outside), ("c", None)]
    counted, covers, issues, _px = run.count_group(shapes, ["a", "b", "c", "d"], [THREE, SHARE], readers, cells)
    assert list(counted) == ["a"] and list(covers) == ["a"]
    assert {(i["boundary_id"], i["outcome"]) for i in issues} == {("b", "failed"), ("c", "skipped"), ("d", "skipped")}


def test_a_block_reader_reads_through_block_vrts_and_stays_in_its_block(tmp_path, area):
    readers, bounds = area
    path = readers[THREE.id].sets["v"][0].GetDescription()

    def input_vrt(source, block_bounds, dest):
        gdal.BuildVRT(str(dest), [path], outputBounds=block_bounds, xRes=PIXEL, yRes=PIXEL, srcNodata=255, VRTNodata=255)
        return dest

    reader = run.BlockReader(THREE, tmp_path, None, input_vrt)
    row0, col0 = ledger.pixel_row(bounds[3]), ledger.pixel_col(bounds[0])
    got = reader.read(row0 + 10, col0 + 20, 100, 120)["v"]
    want = readers[THREE.id].read(row0 + 10, col0 + 20, 100, 120)["v"]
    np.testing.assert_array_equal(got, want)
    assert list(reader.readers) == ["E030S30"]
    with pytest.raises(ValueError):
        block_edge = ledger.pixel_col(40.0)
        reader.read(row0, block_edge - 10, 10, 20)


def test_strip_bands_read_the_same_windows_and_keep_two_bands(tmp_path, area):
    readers, bounds = area
    path = readers[THREE.id].sets["v"][0].GetDescription()

    def input_vrt(source, block_bounds, dest):
        gdal.BuildVRT(str(dest), [path], outputBounds=block_bounds, xRes=PIXEL, yRes=PIXEL, srcNodata=255, VRTNodata=255)
        return dest

    reader = run.BlockReader(THREE, tmp_path, None, input_vrt, strip_rows=120)
    row0, col0 = ledger.pixel_row(bounds[3]), ledger.pixel_col(bounds[0])
    # Within one band, across one band edge, and across three bands.
    for r, c, rows, cols in ((10, 20, 100, 120), (100, 400, 80, 200), (50, 0, 300, 800), (700, 700, 100, 100)):
        got = reader.read(row0 + r, col0 + c, rows, cols)["v"]
        want = readers[THREE.id].read(row0 + r, col0 + c, rows, cols)["v"]
        np.testing.assert_array_equal(got, want)
        assert len(reader.bands) <= run.STRIP_BANDS_KEPT
    assert run.BlockReader(next(c for c in ledger.all_columns() if c.id.startswith("hansen")), tmp_path).strip_rows == 4000
    assert run.BlockReader(THREE, tmp_path).strip_rows is None


def test_a_block_without_a_hansen_tile_reads_as_no_loss(tmp_path):
    column = next(c for c in ledger.all_columns() if c.id.startswith("hansen"))
    reader = run.BlockReader(column, tmp_path, None, lambda *_a: None)
    values = reader.read(ledger.pixel_row(-25.0), ledger.pixel_col(31.0), 40, 40)
    assert set(values) == {"loss", "cover"} and not any(v.any() for v in values.values())


def test_every_band_is_one_row_with_its_stat_and_period():
    columns = ledger.all_columns()
    periods = {c.id: (date(2026, 10, 21), date(2026, 10, 21)) for c in columns}
    rows = []
    for column in columns:
        part = run.place_stat_rows(column, np.zeros(len(column.bands)), periods[column.id])
        assert len(part) == len(column.bands)
        rows += [(column.id, *r) for r in part]
    assert len(rows) == 87
    assert all(r[4] == 0.0 for r in rows)  # zeros are kept
    # A stat and a period name one value of a sprout; selections are keyed on stat and period.
    assert len({(r[1], r[2]) for r in rows}) == 87
    assert ("cropland-2015-v2", "crops_valid_area", date(2015, 1, 1), date(2015, 12, 31), 0.0) in rows
    assert ("hansen-gfc-2025-v1", "tree_loss_area", date(2025, 1, 1), date(2025, 12, 31), 0.0) in rows
    assert {r[1] for r in rows if r[0] == "power-lines-2026-10-v1"} == {
        "power_lines_distribution_area", "power_lines_sub_transmission_area",
        "power_lines_transmission_area", "power_lines_extra_high_area"}
    assert {r[1] for r in rows if r[0] == "mines-2026-10-v1"} == {"mines_area"}
    assert not any("percent" in r[1] or "coverage" in r[1] for r in rows)


@pytest.mark.skipif(not MIGRATION.exists(), reason="naturewatch-app is not beside this repo")
def test_the_app_migration_registers_every_stat_and_sprout():
    text = MIGRATION.read_text()
    columns = ledger.all_columns()
    named = set(re.findall(r"\('([a-z_]+_area)'", text))
    kinds = re.findall(r"\('([a-z_]+)', '[^']+', '[^']+', '[a-z]+',\s*array\[([^\]]+)\]\)", text)
    for theme, values in kinds:
        named |= {f"{theme}_{v.strip().strip(chr(39)).replace('-', '_')}_area" for v in values.split(",")}
    assert set(run.stat_ids(columns)) - {"crops_area"} <= named
    assert set(run.stat_ids(columns)) - {"crops_area"} == named
    for column in columns:
        assert column.id in text or column.id.startswith("cropland-"), column.id
    assert f"'{run.METHOD_ID}'" in text


def test_plan_groups_take_every_boundary_once_in_block_order():
    rows = []
    for i in range(30):
        lon = -170 + 13 * i
        rows.append({"boundary_id": f"b{i:02d}", "vertices": 100 * (i + 1), "area_km2": 10 * i,
                     "bbox_west": lon, "bbox_east": lon + 1, "bbox_south": -5, "bbox_north": -4})
    groups = run.plan_groups(rows, 6)
    flat = [b for g in groups for b in g]
    assert sorted(flat) == sorted(r["boundary_id"] for r in rows) and len(flat) == len(set(flat))
    blocks = [run.centre_block(next(r for r in rows if r["boundary_id"] == b)) for b in flat]
    assert blocks == sorted(blocks)
    assert len(groups) <= 6


def test_plan_groups_go_north_to_south_within_a_block():
    rows = [{"boundary_id": f"b{i}", "vertices": 10 * i, "area_km2": 1, "bbox_west": 31.0, "bbox_east": 31.5,
             "bbox_south": -21.0 - i, "bbox_north": -20.5 - i} for i in range(8)]
    flat = [b for g in run.plan_groups(list(reversed(rows)), 1) for b in g]
    assert flat == [f"b{i}" for i in range(8)]


def test_blocks_of_pixels_and_cells_name_the_south_west_corner():
    assert run.block_of_pixel(ledger.pixel_row(-25.0), ledger.pixel_col(31.0)) == "E030S30"
    assert run.block_of_cell(round((90 + 25.0) / 0.01), round((180 + 31.0) / 0.01)) == "E030S30"
    assert run.block_of_pixel(ledger.pixel_row(5.0), ledger.pixel_col(-0.5)) == "W010N00"


def test_the_selection_names_the_cap_and_the_place_types():
    rows = [{"place_type_id": "ecoregion"}, {"place_type_id": "conservation_area"}, {"place_type_id": "ecoregion"}]
    selection = run.selection_of(rows, 100_000, "latest vertex_count", False)
    assert selection["vertex_cap"] == 100_000 and selection["count"] == 3
    assert selection["by_place_type"] == {"conservation_area": 1, "ecoregion": 2}
    column = next(c for c in ledger.all_columns() if c.id == "mines-2026-10-v1")
    one = run.run_selection(selection, column, {"path": "gs://x", "sha256": "y"})
    assert "pilot" not in one and one["corrections"]["path"] == "gs://x" and one["tally"].endswith("/0.01/v1/")
    json.dumps(one)


def test_the_job_pins_pyarrow_and_runs_this_script():
    config = run.job_config("gs://nature-watch-bucket/scratch/ledger-run/jobs/x/", 3, 8)
    script = config["taskGroups"][0]["taskSpec"]["runnables"][0]["container"]["commands"][1]
    assert run.PYARROW in script and "grep -v '^pyarrow'" in script
    assert "python3 /tmp/in/stats/run.py run --plan /tmp/in/plan.json" in script
    assert config["allocationPolicy"]["instances"][0]["policy"]["provisioningModel"] == "SPOT"
    for name in run.CODE_FILES:
        assert (run.ROOT / name).exists(), name


def test_a_rerun_keeps_each_group_name(monkeypatch):
    monkeypatch.setattr(run, "code_commit", lambda: "abc")
    plan = {"job": "j", "groups": [["a"], ["b", "c"], ["d"]]}
    rerun = run.rerun_plan(plan, [2, 0])
    assert rerun["groups"] == [["d"], ["a"]] and rerun["group_names"] == ["g0002", "g0000"]
    assert rerun["rerun_of"] == "j" and plan["groups"] == [["a"], ["b", "c"], ["d"]]
    assert int(run.RERUN_SHAPE["memory_mib"]) > int(run.SHAPE["memory_mib"])


def test_each_load_refreshes_the_list_copy_of_its_columns():
    assert run.refresh_sql("ledger") == "select public.refresh_place_crops_percent()"
    assert run.refresh_sql("pressure") == "select public.refresh_place_intact_percent()"
    assert set(run.REFRESH_SQL) == set(run.COLUMN_SETS)


def test_pressure_stats():
    assert run.stat_of("pressure-2015-v1", "tree_loss") == ("dominant_tree_loss_area", 2015)
    assert run.stat_of("pressure-2025-v1", "none") == ("dominant_none_area", 2025)
    columns = run.columns_of({"columns": "pressure"})
    assert [c.id for c in columns] == [f"pressure-{y}-v1" for y in range(2015, 2026)]
    assert len(run.stat_ids(columns)) == 14
    assert [c.id for c in run.columns_of({})] == [c.id for c in ledger.all_columns()]
    assert "cookbook/recipes/pressure-2015-2025-v1.yaml" in run.CODE_FILES


def test_years_rim_equals_column_rim():
    rng = np.random.default_rng(7)
    codes = np.array([0, 1, 5, 6, 11, 12, 13, 255], np.uint8)
    years = rng.choice(codes, size=(11, 8, 9))

    class Years:
        def read(self, row0, col0, rows, cols):
            return years[:, row0:row0 + rows, col0:col0 + cols]

    class Year:
        def __init__(self, column, i):
            self.column, self.i = column, i

        def read(self, row0, col0, rows, cols):
            return {"v": years[self.i, row0:row0 + rows, col0:col0 + cols]}

    windows = [run.RimWindow(0, 0, 4, 5, np.array([0, 1, 3, 3]), np.array([0, 4, 2, 1]), rng.random(4)),
               run.RimWindow(4, 3, 4, 6, np.array([0, 2]), np.array([5, 0]), rng.random(2)),
               run.RimWindow(1, 1, 2, 2, np.array([], int), np.array([], int), np.array([]))]
    got = run.years_rim(Years(), windows)
    for i, column in enumerate(run.columns_of({"columns": "pressure"})):
        want = run.column_rim(Year(column, i), windows)
        assert np.allclose(got[i], want, rtol=0, atol=1e-12)


def test_pressure_shape():
    assert run.PRESSURE_SHAPE["machine"] == "n2-highmem-2"
    assert run.PRESSURE_SHAPE["max_run_seconds"] == 3600 and run.PRESSURE_SHAPE["max_retries"] == 1


# --- the sweep (Central African Units task 03) ---------------------------------


def _row(bid, source="wdpca", vertices=1000, area=100.0):
    return {"boundary_id": bid, "source_id": source, "vertices": vertices, "area_km2": area,
            "bbox_west": 20, "bbox_south": 4, "bbox_east": 21, "bbox_north": 5}


def test_a_sweep_selects_what_the_covers_do_not_hold():
    rows = [_row("a"), _row("b", "car-sdat-2026"), _row("c", run.SWEEP_PILOT_SOURCE)]
    assert [r["boundary_id"] for r in run.sweep_rows(rows, {"a"}, False)] == ["b", "c"]
    assert [r["boundary_id"] for r in run.sweep_rows(rows, {"a"}, True)] == ["c"]
    assert run.sweep_rows(rows, {"a", "b", "c"}, False) == []


def test_a_sweep_has_one_task_for_each_share_of_work_up_to_the_parallel_limit():
    assert run.sweep_tasks([_row("a")]) == 1
    heavy = [_row(str(i), vertices=400_000) for i in range(20)]  # about 200 weight each
    assert run.sweep_tasks(heavy[:2]) == 2
    assert run.sweep_tasks(heavy) == run.PARALLEL


def test_collect_after_a_sweep_keeps_every_covered_boundary():
    old = {"cell_deg": 0.01, "boundaries": {"a": {"version": 1, "file": "boundaries/ledger-001-g0000.parquet"}}}
    new = {"a": {"version": 2, "file": "boundaries/ledger-002-g0000.parquet"},
           "b": {"version": 1, "file": "boundaries/ledger-002-g0000.parquet"}}
    body = run.merged_covers(old, new)
    assert body["boundaries"]["a"]["file"].endswith("ledger-001-g0000.parquet")
    assert set(body["boundaries"]) == {"a", "b"}
    assert body["sweeps"] == [{"files": 1}]
    assert old["boundaries"].keys() == {"a"}  # the read copy is not changed


def test_a_sweep_has_its_own_run_names(monkeypatch):
    monkeypatch.setattr(run, "SWEEP", True)
    monkeypatch.setattr(run, "KIND", "pressure")
    assert run.run_name(False) == "pressure-002"
    assert run.run_name(True, "ledger") == "ledger-002-pilot"
    monkeypatch.setattr(run, "SWEEP", False)
    assert run.run_name(False) == "pressure-001"


def test_a_small_sweep_checks_each_place_once(monkeypatch):
    monkeypatch.setattr(run, "SWEEP", True)
    rows = [_row(str(i), area=float(i + 1)) for i in range(6)]
    places = run.check_places(rows, False)
    assert sorted(places["direct"]) == [str(i) for i in range(6)]
    assert places["rim_pass"] == ["1", "2", "3", "4", "5"]
