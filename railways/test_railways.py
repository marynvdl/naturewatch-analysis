"""Railways rules, burn and tile encoding on fixtures, without network.

Run: python -m pytest railways
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "roads"))
sys.path.insert(0, str(HERE.parent / "tiles"))
sys.path.append(str(HERE))

import rules  # noqa: E402


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"railways_{name}", HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sprout = load("sprout")
tiles = load("tiles")


def flag(*values, between=None):
    return {"values": list(values), "between": between}


@pytest.mark.parametrize(
    "cls, flags, kept",
    [
        ("standard_gauge", None, True),
        ("narrow_gauge", [flag("is_bridge")], True),
        ("light_rail", None, False),
        ("subway", None, False),
        ("tram", [flag("is_abandoned")], False),
        ("unknown", None, False),
        ("unknown", [flag("is_bridge")], False),
        ("unknown", [flag("is_abandoned")], True),
        ("unknown", [flag("is_disused")], True),
        ("unknown", [flag("is_under_construction")], True),
    ],
)
def test_main_lines_and_flagged_unknown_are_kept(cls, flags, kept):
    assert rules.kept(cls, flags) is kept


def test_a_whole_segment_takes_its_status():
    assert rules.pieces("standard_gauge", None) == [(0.0, 1.0, rules.WORKING)]
    assert rules.pieces("unknown", [flag("is_disused")]) == [(0.0, 1.0, rules.DISUSED)]
    assert rules.pieces("unknown", [flag("is_abandoned")]) == [(0.0, 1.0, rules.ABANDONED)]
    assert rules.pieces("unknown", [flag("is_under_construction")]) == [(0.0, 1.0, rules.WORKING)]


def test_tunnel_parts_are_left_out():
    assert rules.pieces("standard_gauge", [flag("is_tunnel", between=[0.2, 0.4])]) == [
        (0.0, 0.2, rules.WORKING), (0.4, 1.0, rules.WORKING)]
    assert rules.pieces("standard_gauge", [flag("is_tunnel")]) == []


def test_flags_split_a_segment_and_abandoned_beats_disused():
    got = rules.pieces("standard_gauge", [flag("is_disused", between=[0.0, 0.6]), flag("is_abandoned", between=[0.5, 1.0])])
    assert got == [(0.0, 0.5, rules.DISUSED), (0.5, 1.0, rules.ABANDONED)]


def test_unknown_burns_only_its_flagged_parts():
    assert rules.pieces("unknown", [flag("is_disused", between=[0.25, 0.75])]) == [(0.25, 0.75, rules.DISUSED)]


def test_burn_is_all_touched_and_the_highest_status_wins():
    import shapely

    bounds = (0.0, 0.0, 0.01, 0.01)  # 40 × 40 cells
    working = shapely.LineString([(0.001, 0.005), (0.009, 0.005)])
    abandoned = shapely.LineString([(0.005, 0.001), (0.005, 0.009)])
    rows = [("standard_gauge", None, working.wkb), ("unknown", [flag("is_abandoned")], abandoned.wkb)]
    mem = sprout.burn(sprout.piece_geometries(rows), bounds)
    band = mem.GetRasterBand(1).ReadAsArray()
    assert set(np.unique(band)) == {0, rules.ABANDONED, rules.WORKING}
    assert band[20, 20] == rules.WORKING or band[19, 20] == rules.WORKING  # the crossing
    assert (band == rules.ABANDONED).sum() > 25


def test_tiles_encode_status_and_shade_at_every_zoom():
    import transcode

    share = np.zeros((tiles.SIZE, tiles.SIZE), np.float32)
    status = np.zeros_like(share, dtype=np.uint8)
    share[0, 0], status[0, 0] = tiles.SHARE_FULL, rules.ABANDONED  # share_full: the darkest shade
    share[0, 1], status[0, 1] = 0.0001, rules.WORKING  # a trace keeps shade 1
    below = transcode.decode_rgba(tiles.encode(tiles.RailTile(share, status, tiles.TOP_ZOOM - 1)))
    assert below[0, 0, 0] == rules.ABANDONED * 16 + 8 and below[0, 1, 0] == rules.WORKING * 16 + 1
    assert below[0, 2, 3] == 0  # no rail is transparent
    top = transcode.decode_rgba(tiles.encode(tiles.RailTile(share, status, tiles.TOP_ZOOM)))
    assert top[0, 1, 0] == rules.WORKING * 16 + 8  # solid at the top zoom
    assert len(tiles.reds()) == 1 + 3 * tiles.SHARE_STEPS


def test_reduce_means_the_share_and_keeps_the_highest_status():
    size = tiles.SIZE
    a = tiles.RailTile(np.full((size, size), 0.4, np.float32), np.full((size, size), rules.ABANDONED, np.uint8), 11)
    b = tiles.RailTile(np.zeros((size, size), np.float32), np.zeros((size, size), np.uint8), 11)
    b.share[:2, :2], b.status[:2, :2] = 1.0, rules.WORKING
    parent = tiles.reduce({(0, 0): a, (1, 0): b})
    assert parent.zoom == 10
    assert parent.share[0, 0] == pytest.approx(0.4)
    assert parent.status[0, 0] == rules.ABANDONED
    assert parent.status[0, size // 2] == rules.WORKING  # b's 2 × 2 corner
    assert parent.share[0, size // 2] == pytest.approx(1.0)
    assert parent.share[size - 1, 0] == 0 and parent.status[size - 1, 0] == 0


def test_root_round_trips():
    tile = tiles.RailTile(np.ones((2, 2), np.float32), np.full((2, 2), 3, np.uint8), 5)
    back = tiles.load_root(tiles.save_root(tile))
    assert back.zoom == 5 and back.status.tolist() == tile.status.tolist()
