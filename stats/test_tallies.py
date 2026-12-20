"""Checks for the tally COGs job. Synthetic rasters and shapes, GDAL, and no network.

Run: python -m pytest stats/test_tallies.py
"""
import importlib.util
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from osgeo import gdal
from shapely.geometry import box

_spec = importlib.util.spec_from_file_location("stats_tallies", Path(__file__).parent / "tallies.py")
tallies = importlib.util.module_from_spec(_spec)
sys.modules["stats_tallies"] = tallies
_spec.loader.exec_module(tallies)
ledger = tallies.ledger
PIXEL = ledger.PIXEL


def write_tif(path: Path, west: float, north: float, values: np.ndarray, nodata=None) -> Path:
    rows, cols = values.shape
    ds = gdal.GetDriverByName("GTiff").Create(str(path), cols, rows, 1, gdal.GDT_Byte)
    ds.SetGeoTransform((west, PIXEL, 0, north, 0, -PIXEL))
    ds.SetProjection(ledger.corrections.wgs84().ExportToWkt())
    if nodata is not None:
        ds.GetRasterBand(1).SetNoDataValue(nodata)
    ds.GetRasterBand(1).WriteArray(values)
    ds.FlushCache()
    return path


def snapshot(*features) -> str:
    return json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": fid, "properties": {"years": years, "action": action}, "geometry": shape.__geo_interface__}
        for fid, action, years, shape in features]})


# ---- blocks ---------------------------------------------------------------------


def test_hansen_tiles_name_their_north_west_corner_and_blocks_their_south_west():
    assert tallies.hansen_block("20S_030E") == "E030S30"
    assert tallies.hansen_block("10N_000E") == "E000N00"
    assert tallies.hansen_block("00N_010W") == "W010S10"
    assert ledger.hansen_tile(-20, 30) == "20S_030E"


def test_vrt_blocks_follow_the_vrt_origin():
    # The cropland VRTs start at 170 W, 70 N, not at the global origin.
    text = """<VRTDataset rasterXSize="80000" rasterYSize="80000">
      <GeoTransform>-170, 0.00025, 0, 70, 0, -0.00025</GeoTransform>
      <VRTRasterBand dataType="Byte" band="1">
        <SimpleSource><DstRect xOff="40000" yOff="0" xSize="40000" ySize="40000"/></SimpleSource>
        <SimpleSource><DstRect xOff="0" yOff="40000" xSize="40000" ySize="40000"/></SimpleSource>
      </VRTRasterBand></VRTDataset>"""
    assert tallies.vrt_blocks(text) == ["W160N60", "W170N50"]


def test_the_pilot_blocks_hold_the_windows_and_the_corrections():
    for window in ledger.WINDOWS:
        corners = {(window.west, window.south), (window.east - 1e-6, window.north - 1e-6)}
        for lon, lat in corners:
            name = ledger_block(lon, lat)
            assert name in tallies.PILOT, (window.name, name)
    assert ledger_block(31.534, -25.283) in tallies.PILOT  # a Kruger removal
    assert ledger_block(35.263, -15.010) in tallies.PILOT  # the sand mine
    assert ledger_block(24.413, 8.121) in tallies.PILOT  # the 2026 mine


def ledger_block(lon, lat):
    import math
    return tallies.batch.block_name(math.floor(lon / 10) * 10, math.floor(lat / 10) * 10)


def test_groups_cover_every_block_once():
    columns = {"cropland-2024-v2": ["E030S30", "E030S20"], "hansen-gfc-2025-v1": ["E030S20"], "roads-2026-10-v1": ["E000N00"]}
    blocks = ["E000N00", "E030S20", "E030S30"]
    groups = tallies.plan_groups(columns, blocks, 2)
    assert sorted(b for g in groups for b in g) == blocks
    assert tallies.block_weight(["cropland-2024-v2", "hansen-gfc-2025-v1"]) > tallies.block_weight(["roads-2026-10-v1"])


# ---- reading a block -----------------------------------------------------------


def test_a_block_vrt_pads_with_the_source_nodata(tmp_path):
    # A source over 0.1 x 0.1 degrees inside a 0.2 x 0.2 "block".
    src = write_tif(tmp_path / "s.tif", 30.1, -20.1, np.ones((400, 400), np.uint8), nodata=255)
    dest = tallies.input_vrt((str(src), 1), (30.0, -20.2, 30.2, -20.0), tmp_path / "b.vrt")
    out = gdal.Open(str(dest)).ReadAsArray()
    assert out.shape == (800, 800)
    assert (out[400:, 400:] == 1).all() and (out[:400] == 255).all() and (out[:, :400] == 255).all()


def test_a_block_vrt_pads_with_zero_without_nodata(tmp_path):
    src = write_tif(tmp_path / "s.tif", 30.1, -20.1, np.full((400, 400), 3, np.uint8))
    dest = tallies.input_vrt((str(src), 1), (30.0, -20.2, 30.2, -20.0), tmp_path / "b.vrt")
    out = gdal.Open(str(dest)).ReadAsArray()
    assert (out[400:, 400:] == 3).all() and (out[:400] == 0).all()


def test_a_block_without_a_hansen_lossyear_tile_has_no_input(tmp_path, monkeypatch):
    monkeypatch.setattr(ledger, "hansen_sources", lambda layer, bounds: [])
    assert tallies.input_vrt(("hansen", "lossyear"), (30, -30, 40, -20), tmp_path / "l.vrt") is None


def test_tally_through_a_block_vrt_equals_the_direct_tally(tmp_path):
    column = ledger.Column("t-v1", {"v": ("unused", 1)}, (("valid", lambda x: x["v"] != 255), ("one", lambda x: x["v"] == 1)))
    rng = np.random.default_rng(3)
    values = rng.choice(np.array([0, 1, 255], np.uint8), size=(400, 400))
    src = write_tif(tmp_path / "s.tif", 30.0, -20.0, values, nodata=255)
    vrt = tallies.input_vrt((str(src), 1), (30.0, -20.1, 30.1, -20.0), tmp_path / "b.vrt")
    via_vrt, r0, c0 = tallies.tally_block(column, {"v": vrt}, None)
    direct, r1, c1 = ledger.tally(ledger.Reader(column, {"v": src}), tallies.K)
    assert (r0, c0) == (r1, c1)
    assert np.array_equal(via_vrt, direct)


# ---- mine corrections ----------------------------------------------------------


def mines_column():
    column = next(c for c in ledger.all_columns() if c.id == "mines-2026-10-v1")
    assert column.corrections == "mines-2026-10-v1" and column.fixes_year is None
    return column


def test_mine_corrections_apply_whatever_their_years(tmp_path):
    column = mines_column()
    values = np.zeros((40, 40), np.uint8)
    values[:, 20:] = 4  # an OSM quarry over the east half
    src = write_tif(tmp_path / "m.tif", 30.0, -20.0, values)
    cell = lambda c0, c1: box(30.0 + c0 * PIXEL + PIXEL / 4, -20.0 - 40 * PIXEL, 30.0 + c1 * PIXEL - PIXEL / 4, -20.0)
    text = snapshot(
        ("a", "add", [2026], cell(0, 10)),  # columns 0-9 become mine
        ("b", "remove", [2000, 2001], cell(30, 40)),  # columns 30-39 are not
        ("c", "add", [2016], cell(5, 35)),  # overlaps both: remove wins in 30-34
    )
    fixes = ledger.column_fixes(column, text, ledger.corrections.sha256(text.encode()))
    assert len(fixes) == 3
    out = ledger.Reader(column, {"v": src}, fixes).read(ledger.pixel_row(-20.0), ledger.pixel_col(30.0), 40, 40)["v"]
    mine = out != 0
    assert mine[:, :30].all()
    assert not mine[:, 30:].any()
    assert (out[:, 20:30] == 4).all()  # an add keeps the source bits where there are some
    assert (out[:, :5] == ledger.MINE_ADDED).all()


def test_cropland_takes_only_its_year_and_only_removals():
    column = next(c for c in ledger.all_columns() if c.id == "cropland-2024-v2")
    shape = box(30.0, -20.01, 30.01, -20.0)
    text = snapshot(("a", "remove", [2023], shape), ("b", "remove", [2024], shape))
    assert [f.id for f in ledger.column_fixes(column, text, ledger.corrections.sha256(text.encode()))] == ["b"]
    bad = snapshot(("c", "add", [2024], shape))
    try:
        ledger.column_fixes(column, bad, ledger.corrections.sha256(bad.encode()))
    except SystemExit as exc:
        assert "add" in str(exc)
    else:
        raise AssertionError("cropland took an add")


def test_a_changed_snapshot_stops_the_run():
    text = snapshot(("a", "add", [2026], box(0, 0, 1, 1)))
    try:
        ledger.column_fixes(mines_column(), text, "0" * 64)
    except SystemExit as exc:
        assert "SHA-256" in str(exc)
    else:
        raise AssertionError("a different snapshot was read")


# ---- outputs -----------------------------------------------------------------------


def test_an_all_zero_block_records_zero_bytes():
    column = mines_column()
    record = tallies.block_record(column, "E030S30", np.zeros((1, 1000, 1000)), 0, 1.0)
    assert record["bytes"] == 0 and record["bands"] == {"any": 0.0} and record["column"] == column.id


def test_the_tally_vrt_places_each_block_and_names_each_band():
    column = next(c for c in ledger.all_columns() if c.id == "roads-2026-10-v1")
    root = ET.fromstring(tally_text := tallies.tally_vrt_text(column, ["E030S30", "W180N80"]))
    assert root.get("rasterXSize") == "36000" and root.get("rasterYSize") == "18000"
    bands = root.findall("VRTRasterBand")
    assert [b.findtext("Description") for b in bands] == [name for name, _fn in column.bands]
    assert all(b.get("dataType") == "Float32" for b in bands)
    assert "NoDataValue" not in tally_text
    rects = [(r.get("xOff"), r.get("yOff")) for r in bands[0].iter("DstRect")]
    # E030S30: 30 E is cell 21000, 20 S is cell 11000. W180N80: cell 0, 0.
    assert rects == [("21000", "11000"), ("0", "0")]


def test_the_manifest_follows_the_recipes():
    by_id = {c.id: c for c in ledger.all_columns()}
    assert len(by_id) == 21 and sum(len(c.bands) for c in by_id.values()) == 87
    hansen = by_id["hansen-gfc-2025-v1"]
    records = {"E030S30": {"bytes": 10, "bands": {n: 1.0 for n, _ in hansen.bands}},
               "E030S20": {"bytes": 0, "bands": {n: 0.0 for n, _ in hansen.bands}}}
    body = tallies.manifest(hansen, ["E030S20", "E030S30"], records, "abc", None)
    assert body["cell_deg"] == 0.01 and body["dtype"] == "float32" and body["units"] == "km2"
    assert [b["name"] for b in body["bands"]] == [f"loss_{y}" for y in range(2001, 2026)]
    assert body["blocks_with_data"] == ["E030S30"] and body["bytes"] == 10
    assert body["totals_km2"]["loss_2001"] == 1.0
    for cid, column in by_id.items():
        if cid.startswith("cropland-"):
            assert column.corrections == f"cropland-{cid.split('-')[1]}-v4"
        elif cid == "mines-2026-10-v1":
            assert ledger.load(column.corrections)["corrections"]["path"].endswith("/mines/2026-12-19/corrections.geojson")
        else:
            assert column.corrections is None, cid


def test_the_job_installs_the_stats_requirements_and_runs_this_script():
    config = tallies.job_config("gs://nature-watch-bucket/scratch/tallies/jobs/x/", 3)
    script = config["taskGroups"][0]["taskSpec"]["runnables"][0]["container"]["commands"][1]
    assert "pip install" in script and "stats/requirements.txt" in script and "cookbook/requirements.txt" in script
    assert "python3 /tmp/in/stats/tallies.py run --plan /tmp/in/plan.json" in script
    assert config["taskGroups"][0]["parallelism"] == "3"
    assert config["allocationPolicy"]["instances"][0]["policy"]["provisioningModel"] == "SPOT"
    for name in tallies.CODE_FILES:
        assert (tallies.ROOT / name).exists(), name
