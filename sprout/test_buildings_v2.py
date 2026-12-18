"""Tests for sprout/buildings_v2.py: the speckle rule across block edges, and the v2 recipe."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import buildings_v2 as v2  # noqa: E402
from buildings_v2 import gdal  # noqa: E402

RECIPE = v2.v1.load_recipe(v2.DEFAULT_RECIPE)
FLOOR, SEED, RADIUS = v2.speckle_settings(RECIPE)
GOOGLE, TEMPO = 1, 2


def dataset(share: np.ndarray, source: np.ndarray):
    ds = gdal.GetDriverByName("MEM").Create("", share.shape[1], share.shape[0], 2, gdal.GDT_Byte)
    ds.GetRasterBand(1).WriteArray(share)
    ds.GetRasterBand(2).WriteArray(source)
    return ds


def test_settings_are_the_approved_rule():
    assert (FLOOR, SEED, RADIUS) == (0.012, 0.15, 72)


def test_a_seed_in_the_next_block_keeps_a_cell():
    """Two blocks side by side at column 200. A faint Google cell 72 cells from a seed across the edge is kept;
    one 73 cells away is not, and a block read on its own would lose both."""
    share = np.zeros((10, 400), np.uint8)
    source = np.full((10, 400), GOOGLE, np.uint8)
    share[5, 250] = 40  # the seed, 0.16, in the right block
    share[5, 178] = 10  # 72 cells left of the seed, in the left block: kept
    share[5, 177] = 10  # 73 cells away: not kept
    ds = dataset(share, source)
    left = v2.clean_rows(ds, 0, 0, 200, 10, FLOOR, SEED, RADIUS)
    assert left["share"][5, 178] == 10
    assert left["share"][5, 177] == 0
    alone = dataset(share[:, :200].copy(), source[:, :200].copy())
    assert v2.clean_rows(alone, 0, 0, 200, 10, FLOOR, SEED, RADIUS)["share"][5, 178] == 0


def test_a_seed_in_the_next_strip_counts():
    share = np.zeros((300, 10), np.uint8)
    source = np.full((300, 10), GOOGLE, np.uint8)
    share[150, 5] = 40
    share[78, 5] = 10  # 72 rows above the seed, in the strip of rows 0-99
    ds = dataset(share, source)
    assert v2.clean_rows(ds, 0, 0, 10, 100, FLOOR, SEED, RADIUS)["share"][78, 5] == 10


def test_tempo_nodata_and_source_unchanged():
    share = np.array([[255, 2, 4, 1]], np.uint8)
    source = np.array([[0, TEMPO, GOOGLE, GOOGLE]], np.uint8)
    out = v2.clean_rows(dataset(share, source), 0, 0, 4, 1, FLOOR, SEED, RADIUS)
    assert out["share"].tolist() == [[255, 2, 0, 0]]
    assert out["source"].tolist() == source.tolist()  # a Google cell set to 0 keeps source 1
    counts = out["counts"]
    assert (counts["google_cells"], counts["tempo_cells"], counts["tempo_changed"]) == (2, 1, 0)
    assert (counts["google_floor_zeroed"], counts["google_seed_zeroed"]) == (1, 1)  # 1 < 3 is floored; 4 has no seed


def test_matches_speckle_rule_on_the_whole_array():
    rng = np.random.default_rng(1)
    share = rng.choice([0, 1, 2, 5, 20, 40, 255], size=(500, 500), p=[0.6, 0.1, 0.1, 0.1, 0.05, 0.005, 0.045]).astype(np.uint8)
    source = rng.choice([GOOGLE, TEMPO], size=(500, 500), p=[0.8, 0.2]).astype(np.uint8)
    whole = v2.speckle_rule(share, source, FLOOR, SEED, RADIUS)
    ds = dataset(share, source)
    for r in range(0, 500, 128):
        n = min(128, 500 - r)
        assert (v2.clean_rows(ds, 100, r, 300, n, FLOOR, SEED, RADIUS)["share"] == whole[r : r + n, 100:400]).all()


def test_groups_cover_every_block_once():
    records = {f"B{i:03d}": {"bytes": i * 1_000_000} for i in range(40)}
    groups = v2.plan_groups(records, 7)
    names = [n for g in groups for n in g]
    assert sorted(names) == sorted(records) and len(groups) == 7


def test_v2_recipe_differs_from_v1_only_in_the_sprout_and_tiles():
    load = lambda name: yaml.safe_load((v2.ROOT / "cookbook" / "recipes" / name).read_text())  # noqa: E731
    one, two = load("buildings-2023-v1.yaml"), load("buildings-2023-v2.yaml")
    assert {k: v for k, v in one.items() if k not in ("id", "sprout", "tiles")} == {
        k: v for k, v in two.items() if k not in ("id", "sprout", "tiles")
    }
    s1, s2 = dict(one["sprout"]), dict(two["sprout"])
    assert s2.pop("google_speckle") == one["tiles"]["google_speckle"]
    assert s2.pop("from") == s1["path"] + s1["vrt"]
    assert (s2.pop("id"), s2.pop("path")) == ("buildings-2023-v2", "gs://nature-watch-bucket/sprouts/buildings/2023/v2/")
    s1.pop("id"), s1.pop("path")
    assert s1 == s2
    assert two["tiles"] == {"path": one["tiles"]["path"], "built_from": "buildings-2023-v1"}
