"""Tests for sprout/pressure.py and dams/sprout.py: the class order, the years, the corrections and the tallies."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    module = sys.modules.get(name)
    if module is None:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return module


p = _load("pressure", ROOT / "sprout" / "pressure.py")
dams = _load("dams_sprout", ROOT / "dams" / "sprout.py")
C = p.CODE


def blank(shape=(2, 3), land=True) -> dict:
    x = {name: np.zeros(shape, np.uint8) for name in p.inputs()}
    x["datamask"][:] = 1 if land else 0
    return x


def test_the_recipe_order_is_the_design():
    assert p.NAMES == ["none", "built", "mines", "oil_gas_sites", "power_sites", "dams", "roads", "railways",
                       "power_lines", "pipelines", "water_works", "cropland", "tree_loss", "water"]
    assert p.YEARS == tuple(range(2015, 2026))
    assert p.BUILT_FLOOR == 50 and p.COVER_THRESHOLD == 10


def test_the_first_pressure_wins():
    x = blank((1, 4))
    x["roads"][0, :] = 1
    x["crop_2020"][0, :2] = p.CROP
    x["built"][0, 0] = p.BUILT_FLOOR
    x["built"][0, 1] = p.BUILT_FLOOR - 1  # under the floor: not built
    x["loss"][0, 3], x["cover"][0, 3] = 1, 50
    got = p.classify(x)[p.YEARS.index(2020), 0]
    assert got.tolist() == [C["built"], C["roads"], C["roads"], C["roads"]]


def test_without_a_pressure_the_datamask_decides():
    x = blank((1, 3))
    x["datamask"][0] = [1, 2, 0]
    assert p.classify(x)[0, 0].tolist() == [C["none"], C["water"], p.NODATA]


def test_a_pressure_on_water_or_nodata_keeps_its_class():
    x = blank((1, 2))
    x["datamask"][0] = [2, 0]
    x["oil_gas_sites"][0] = 6
    assert p.classify(x)[0, 0].tolist() == [C["oil_gas_sites"], C["oil_gas_sites"]]


def test_dated_layers_count_from_their_year_and_undated_ones_every_year():
    x = blank((1, 3))
    x["dams"][0] = 1
    x["dams_since"][0] = [122, 0, 100]  # 2022, undated, 2000
    out = p.classify(x)[:, 0]
    assert out[p.YEARS.index(2021)].tolist() == [C["none"], C["dams"], C["dams"]]
    assert out[p.YEARS.index(2022)].tolist() == [C["dams"], C["dams"], C["dams"]]


def test_before_its_year_a_pixel_falls_to_the_next_pressure():
    x = blank((1, 1))
    x["mines"][0, 0], x["mines_since"][0, 0] = 1, 118  # 2018
    x["crop_2016"][0, 0] = p.CROP
    out = p.classify(x)[:, 0, 0]
    assert out[p.YEARS.index(2016)] == C["cropland"]
    assert out[p.YEARS.index(2018)] == C["mines"]


def test_cropland_2025_is_2024_and_tree_loss_grows():
    x = blank((1, 2))
    x["crop_2024"][0, 0] = p.CROP
    x["loss"][0, 1], x["cover"][0, 1] = 20, 10  # lost in 2020, at the threshold
    out = p.classify(x)[:, 0]
    assert out[p.YEARS.index(2025), 0] == C["cropland"]
    assert out[p.YEARS.index(2019), 1] == C["none"] and out[p.YEARS.index(2020), 1] == C["tree_loss"]
    x["cover"][0, 1] = 9
    assert p.classify(x)[p.YEARS.index(2025), 0, 1] == C["none"]


def test_corrections_apply_in_their_years():
    x = blank((1, 2))
    x["mines"][0, 0] = 1
    x["crop_2018"][0, 1] = p.CROP
    remove = np.array([[True, False]])
    add = np.array([[False, True]])
    masks = {("mines_remove", 2020): remove, ("mines_add", 2021): add, ("crop", 2018): np.array([[False, True]])}
    out = p.classify(x, masks)[:, 0]
    assert out[p.YEARS.index(2019)].tolist() == [C["mines"], C["none"]]
    assert out[p.YEARS.index(2020), 0] == C["none"]
    assert out[p.YEARS.index(2018), 1] == C["none"]  # the cropland remove of 2018
    assert out[p.YEARS.index(2021), 1] == C["mines"]


def test_classify_equals_the_reference_on_random_pixels():
    rng = np.random.default_rng(3)
    shape = (40, 40)
    x = {}
    for name in p.inputs():
        if name.endswith("_since"):
            x[name] = rng.choice([0, 110, 115, 118, 125], shape).astype(np.uint8)
        elif name.startswith("crop_"):
            x[name] = rng.choice([0, p.CROP, p.CROP_NODATA], shape, p=[0.7, 0.2, 0.1]).astype(np.uint8)
        elif name == "built":
            x[name] = rng.choice([0, 10, 50, 200, p.BUILT_NODATA], shape, p=[0.8, 0.05, 0.05, 0.05, 0.05]).astype(np.uint8)
        elif name == "loss":
            x[name] = rng.integers(0, 26, shape).astype(np.uint8)
        elif name == "cover":
            x[name] = rng.integers(0, 101, shape).astype(np.uint8)
        elif name == "datamask":
            x[name] = rng.integers(0, 3, shape).astype(np.uint8)
        else:
            x[name] = (rng.random(shape) < 0.08).astype(np.uint8) * rng.integers(1, 5, shape).astype(np.uint8)
    masks = {("mines_add", 2020): rng.random(shape) < 0.05, ("mines_remove", 2023): rng.random(shape) < 0.3,
             ("crop", 2017): rng.random(shape) < 0.3}
    out = p.classify(x, masks)
    for i, year in enumerate(p.YEARS):
        for r in range(shape[0]):
            for c in range(shape[1]):
                assert out[i, r, c] == p.reference_class(x, r, c, year, masks)


def test_the_strip_tally_equals_the_ledger_tally():
    rng = np.random.default_rng(5)
    k = 4
    classes = rng.choice([*range(14), p.NODATA], (len(p.YEARS), 8, 12)).astype(np.uint8)
    areas = rng.random(8) + 0.5
    got = p.strip_tally(classes, areas, k)
    for i in range(len(p.YEARS)):
        want = p.ledger.sorted_cells(p.class_index(classes[i]), len(p.NAMES), areas, 2, k, 3)
        assert np.allclose(got[i], want, rtol=1e-12, atol=0)
    # The classes of a cell add up to its pixels that are not nodata.
    valid = (classes != p.NODATA) * areas[None, :, None]
    assert np.allclose(got.sum(axis=1), valid.reshape(len(p.YEARS), 2, k, 3, k).sum(axis=(2, 4)))


def test_the_ledger_column_reads_the_year_band():
    column = p.ledger.pressure_column(2017)
    assert column.id == "pressure-2017-v1"
    assert column.sources["v"][1] == 3
    assert [name for name, _fn in column.bands] == p.NAMES
    v = np.array([[0, 13, 255, 12]], np.uint8)
    assert column.classes({"v": v}).tolist() == [[0, 13, 14, 12]]


def test_dam_since_codes_and_the_earliest_year():
    assert dams.since_code(None) == 0 and dams.since_code(1850) == 1 and dams.since_code(2022) == 122
    a = np.array([[0, 122, 85]], np.uint8)
    b = np.array([[110, 0, 90]], np.uint8)
    assert dams.earliest(a, b).tolist() == [[110, 122, 85]]
    kind = np.array([[0, 1, 2]], np.uint8)
    assert dams.since_band(kind, a, b).tolist() == [[0, 122, 85]]


def test_dam_record_blocks_are_named_by_their_south_west_corner():
    assert dams.record_block(30, -30) == "30S_030E"
    assert dams.record_block(-10, 0) == "00N_010W"
    near = dams.record_blocks_near((31.0, -26.0, 32.0, -25.0))
    assert "30S_030E" in near and "20S_030E" in near and "40S_030E" in near and len(near) == 9


def test_sprout_vrt_places_blocks():
    from osgeo import gdal
    record = {"block": "E030S20", "bytes": 1, "width": 40000, "height": 40000,
              "transform": [30.0, p.ledger.PIXEL, 0, -20.0, 0, -p.ledger.PIXEL]}
    ds = gdal.Open(p.sprout_vrt_text([record]))
    assert ds.RasterCount == len(p.YEARS)
    assert ds.GetRasterBand(1).GetDescription() == "2015"
    assert ds.GetRasterBand(11).GetNoDataValue() == p.NODATA
    assert "<DstRect xOff=\"840000\" yOff=\"440000\"" in p.sprout_vrt_text([record])
