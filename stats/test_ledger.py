"""Checks for the ledger sample. They use synthetic pixels and shapes, GDAL and exactextract, and no network.

Run: python -m pytest stats/test_ledger.py
"""
import importlib.util
import dataclasses
import json
import sys
from pathlib import Path

import numpy as np
import pytest
from osgeo import gdal
from shapely import affinity
from shapely.geometry import MultiPolygon, Polygon, box

_spec = importlib.util.spec_from_file_location("stats_ledger", Path(__file__).parent / "ledger.py")
ledger = importlib.util.module_from_spec(_spec)
sys.modules["stats_ledger"] = ledger
_spec.loader.exec_module(ledger)

PIXEL = ledger.PIXEL
COLUMN = ledger.Column(
    "test-v1",
    {"v": ("unused", 1)},
    (("valid", lambda x: x["v"] != 255), ("one", lambda x: x["v"] == 1), ("two", lambda x: x["v"] == 2)),
)


def write_tif(path: Path, west: float, north: float, values: np.ndarray) -> Path:
    rows, cols = values.shape
    ds = gdal.GetDriverByName("GTiff").Create(str(path), cols, rows, 1, gdal.GDT_Byte)
    ds.SetGeoTransform((west, PIXEL, 0, north, 0, -PIXEL))
    ds.SetProjection(ledger.corrections.wgs84().ExportToWkt())
    ds.GetRasterBand(1).WriteArray(values)
    ds.FlushCache()
    return path


def random_values(rows: int, cols: int, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    values = rng.choice(np.array([0, 1, 2, 255], dtype=np.uint8), size=(rows, cols), p=[0.5, 0.3, 0.15, 0.05])
    return values


@pytest.fixture
def area(tmp_path):
    """0.2 x 0.2 degrees at 24.8-25.0 S, 31.0-31.2 E, with a 1 degree line inside at 31.0? no: at 25 S edge."""
    west, north = 31.0, -24.8
    path = write_tif(tmp_path / "v.tif", west, north, random_values(800, 800))
    return ledger.Reader(COLUMN, {"v": path}), (west, north - 0.2, west + 0.2, north)


def odd_shape(bounds):
    """A rotated multipart shape with a hole, not on the pixel grid."""
    west, south, east, north = bounds
    outer = Polygon([(west + 0.013, south + 0.021), (east - 0.031, south + 0.007), (east - 0.002, north - 0.06),
                     (west + 0.09, north - 0.0017), (west + 0.004, north - 0.05)])
    hole = affinity.scale(outer, 0.3, 0.3)
    part = Polygon(outer.exterior.coords, [hole.exterior.coords])
    island = box(east - 0.03, north - 0.03, east - 0.0123, north - 0.0071)
    return MultiPolygon([part.difference(island.buffer(0.001)), island])


@pytest.mark.parametrize("cell_deg", ledger.CELL_SIZES)
def test_interior_plus_rim_equals_the_direct_count(area, cell_deg):
    reader, bounds = area
    k = ledger.cell_pixels(cell_deg)
    tallied = ledger.tally(reader, k)
    shape = odd_shape(bounds)
    cov = ledger.cover(shape, k)
    sums, pixels = ledger.ledger_count(reader, tallied, cov)
    direct = ledger.direct_count(reader, shape)
    assert pixels == len(cov.rim) * k * k
    np.testing.assert_allclose(sums, direct, rtol=1e-9, atol=1e-9)
    if cell_deg == 0.01:
        assert len(cov.interior) > 0 and len(cov.rim) > 0


def test_the_tally_sums_the_whole_window(area):
    reader, bounds = area
    values, _r, _c = ledger.tally(reader, ledger.cell_pixels(0.01))
    whole = ledger.direct_count(reader, box(*bounds))
    np.testing.assert_allclose(values.sum(axis=(1, 2)), whole, rtol=1e-12)


def test_a_boundary_on_cell_edges_has_no_rim(area):
    reader, bounds = area
    west, _south, _east, north = bounds
    k = ledger.cell_pixels(0.01)
    size = k * PIXEL
    # Cell edges as the cover computes them.
    row0, col0 = ledger.pixel_row(north) // k, ledger.pixel_col(west) // k
    edge_x = lambda col: ledger.ORIGIN_X + (col0 + col) * size  # noqa: E731
    edge_y = lambda row: ledger.ORIGIN_Y - (row0 + row) * size  # noqa: E731
    shape = MultiPolygon([box(edge_x(2), edge_y(13), edge_x(17), edge_y(4))])
    cov = ledger.cover(shape, k)
    assert len(cov.rim) == 0
    assert len(cov.interior) == 15 * 9
    sums, _ = ledger.ledger_count(reader, ledger.tally(reader, k), cov)
    np.testing.assert_allclose(sums, ledger.direct_count(reader, shape), rtol=1e-12)


def test_a_shape_across_a_10_degree_block_edge(tmp_path):
    """Two blocks behind a VRT, as the sprouts are. Cells never straddle the edge; the shape does."""
    left = write_tif(tmp_path / "a.tif", 9.9, -9.9, random_values(800, 400, seed=2))
    right = write_tif(tmp_path / "b.tif", 10.0, -9.9, random_values(800, 400, seed=3))
    vrt = gdal.BuildVRT(str(tmp_path / "v.vrt"), [str(left), str(right)])
    vrt.FlushCache()
    vrt = None
    reader = ledger.Reader(COLUMN, {"v": tmp_path / "v.vrt"})
    shape = odd_shape((9.9, -10.1, 10.1, -9.9))
    for cell_deg in ledger.CELL_SIZES:
        k = ledger.cell_pixels(cell_deg)
        cov = ledger.cover(shape, k)
        sums, _ = ledger.ledger_count(reader, ledger.tally(reader, k), cov)
        np.testing.assert_allclose(sums, ledger.direct_count(reader, shape), rtol=1e-9, atol=1e-9)
    pieces = list(ledger.pieces(shape))
    assert len(pieces) == 4  # 9-10 and 10-11 E, -10 to -9 and -11 to -10


def test_a_window_clip_keeps_only_the_inside(area):
    reader, bounds = area
    west, south, east, north = bounds
    shape = odd_shape(bounds)
    inner = (west + 0.05, south + 0.05, east - 0.05, north - 0.05)
    k = ledger.cell_pixels(0.01)
    cov = ledger.cover(shape, k, inner)
    sums, _ = ledger.ledger_count(reader, ledger.tally(reader, k), cov)
    np.testing.assert_allclose(sums, ledger.direct_count(reader, shape.intersection(box(*inner))), rtol=1e-9, atol=1e-9)


def test_the_pixel_area_is_the_22_october_formula():
    row = ledger.pixel_row(-25.0)
    assert ledger.row_areas(row, 1)[0] == ledger.cropland.pixel_area_km2(PIXEL, -25.0 - PIXEL, -25.0)


def test_the_reverse_index_names_every_boundary_on_a_cell(area):
    _reader, bounds = area
    west, south, east, north = bounds
    k = ledger.cell_pixels(0.01)
    a = ledger.cover(MultiPolygon([box(west, south, west + 0.1, north)]), k)
    b = ledger.cover(MultiPolygon([box(west + 0.0951, south, east, north)]), k)
    index = ledger.reverse_index({"a": a, "b": b})
    shared = (ledger.pixel_row(north) // k, ledger.pixel_col(west + 0.09) // k)
    assert index[shared] == {"a", "b"}
    assert len(index) == 20 * 20


def test_a_cover_stays_on_the_grid_at_180_and_90():
    """A shape stored a hair past the world's edge, as the Transantarctic Mountains tundra is."""
    k = ledger.cell_pixels(0.01)
    shape = MultiPolygon([Polygon([(179.5, -89.5), (180.0000000000001, -89.5), (180.0000000000001, -90.0000000000001),
                                   (179.5, -90.0000000000001)])])
    cov = ledger.cover(shape, k)
    cells = np.concatenate([cov.interior, cov.rim])
    assert cells[:, 1].max() == ledger.pixel_col(180) // k - 1
    assert cells[:, 0].max() == ledger.pixel_row(-90) // k - 1
    assert len({(int(r), int(c)) for r, c in cells}) == len(cells) == 50 * 50


def test_a_cover_writes_to_parquet(area, tmp_path):
    import pyarrow.parquet as pq

    _reader, bounds = area
    cov = ledger.cover(odd_shape(bounds), ledger.cell_pixels(0.01))
    ledger.write_cover(tmp_path / "c.parquet", "b1", 2, cov)
    with open(tmp_path / "c.parquet", "rb") as handle:
        table = pq.read_table(handle)
    assert table.num_rows == len(cov.interior) + len(cov.rim)
    assert sum(table.column("rim").to_pylist()) == len(cov.rim)


def test_corrections_clear_cropland_by_pixel_centre(tmp_path):
    values = np.ones((40, 40), dtype=np.uint8)
    values[0, 0] = 255
    path = write_tif(tmp_path / "v.tif", 31.0, -25.0, values)
    # Covers the centres of columns 0-9 and rows 0-19.
    shape = box(31.0, -25.0 - 20 * PIXEL, 31.0 + 10 * PIXEL - PIXEL / 4, -25.0)
    text = json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": "c1", "properties": {"years": [2024], "action": "remove"}, "geometry": shape.__geo_interface__}]})
    fixes = ledger.corrections.parse(text)
    column = dataclasses.replace(COLUMN, fix=ledger.crop_column(2024).fix)
    reader = ledger.Reader(column, {"v": path}, fixes)
    out = reader.read(ledger.pixel_row(-25.0), ledger.pixel_col(31.0), 40, 40)["v"]
    assert out[0, 0] == 255
    assert (out[:20, :10] != 1).sum() == 20 * 10
    assert (out[20:, :] == 1).all() and (out[:, 10:] == 1).all()


def test_a_missing_hansen_tile_reads_as_zero(tmp_path, monkeypatch):
    tile = write_tif(tmp_path / "loss.tif", 30.0, 0.0, np.full((400, 400), 7, dtype=np.uint8))
    monkeypatch.setattr(ledger, "hansen_sources", lambda layer, bounds: [str(tile)])
    # The window reaches 0.05 degrees north of the only tile.
    dest = tmp_path / "out.tif"
    ledger.fetch_window(("hansen", "lossyear"), (30.0, -0.05, 30.05, 0.05), dest)
    out = gdal.Open(str(dest)).ReadAsArray()
    assert out.shape == (400, 200)
    assert (out[:200] == 0).all() and (out[200:] == 7).all()


def test_hansen_tiles_are_named_by_the_north_west_corner():
    assert ledger.hansen_tiles((37.5, -10.5, 38.5, -7.5)) == ["00N_030E", "10S_030E"]
    assert ledger.hansen_tiles((6.0, 4.5, 7.0, 5.5)) == ["10N_000E"]
    assert ledger.hansen_tile(10, -20) == "10N_020W"


def test_every_column_comes_from_its_recipe():
    columns = {c.id: c for c in ledger.all_columns()}
    assert len([c for c in columns if c.startswith("cropland-")]) == 10
    bands = {cid: [name for name, _ in c.bands] for cid, c in columns.items()}
    assert bands["roads-2026-10-v1"] == ["level_track", "level_minor", "level_main", "level_major"]
    assert len(bands["power-sites-2026-10-v1"]) == 10
    assert len(bands["oil-gas-sites-2026-10-v1"]) == 11
    assert bands["mines-2026-10-v1"] == ["any"] and bands["pipelines-2026-10-v1"] == ["any"]
    assert bands["dams-2026-10-v3"] == ["kind_reservoir", "kind_dam"]
    assert bands["hansen-gfc-2025-v1"][0] == "loss_2001" and bands["hansen-gfc-2025-v1"][-1] == "loss_2025"
    assert bands["buildings-2023-v2"] == ["valid", "built"]
    assert columns["roads-2026-10-v1"].sources["v"][0].endswith("roads/2026-10/v1/roads-2026-10.vrt")
    assert columns["buildings-2023-v2"].sources["v"][0].endswith("buildings/2023/v2/buildings-2023.vrt")


def test_hansen_counts_loss_only_at_the_cover_threshold():
    hansen = ledger.hansen_column()
    fn = dict(hansen.bands)["loss_2003"]
    x = {"loss": np.array([3, 3, 3, 4]), "cover": np.array([9, 10, 80, 80])}
    assert fn(x).tolist() == [False, True, True, False]


@pytest.mark.parametrize("name", ["roads-2026-10-v1", "oil-gas-sites-2026-10-v1", "hansen-gfc-2025-v1"])
def test_the_one_pass_tally_equals_the_band_by_band_tally(tmp_path, name):
    column = ledger.hansen_column() if name.startswith("hansen") else ledger.kind_column(name)
    rng = np.random.default_rng(7)
    files = {}
    for source in column.sources:
        high = 101 if source == "cover" else 30
        values = rng.integers(0, high, size=(400, 400)).astype(np.uint8)
        values[rng.random(values.shape) < 0.6] = 0
        files[source] = write_tif(tmp_path / f"{source}.tif", 31.0, -24.8, values)
    sorted_, *_ = ledger.tally(ledger.Reader(column, files), 40)
    banded, *_ = ledger.tally(ledger.Reader(dataclasses.replace(column, classes=None), files), 40)
    assert banded.sum() > 0
    np.testing.assert_allclose(sorted_, banded, rtol=0, atol=1e-12)
