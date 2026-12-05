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


def wkb(points):
    from osgeo import ogr

    line = ogr.Geometry(ogr.wkbLineString)
    for x, y in points:
        line.AddPoint_2D(x, y)
    return line.ExportToIsoWkb()


def test_substring_matches_shapely():
    shapely = pytest.importorskip("shapely")
    from shapely.ops import substring

    points = np.array([(0.0, 0.0), (1.0, 0.0), (1.0, 2.0), (4.0, 6.0)])
    line = shapely.LineString(points)
    for a, b in ((0.0, 1.0), (0.0, 0.3), (0.1, 0.25), (0.25, 0.75), (0.6, 1.0), (0.2, 0.2001)):
        expected = np.array(substring(line, a, b, normalized=True).coords)
        assert np.allclose(sprout.substring(points, a, b), expected), (a, b)
    assert sprout.substring(points, 0.5, 0.5) is None


def test_burn_is_all_touched_and_the_highest_status_wins():
    bounds = (0.0, 0.0, 0.01, 0.01)  # 40 × 40 cells
    working = wkb([(0.001, 0.005), (0.009, 0.005)])
    abandoned = wkb([(0.005, 0.001), (0.005, 0.009)])
    rows = [("standard_gauge", None, working), ("unknown", [flag("is_abandoned")], abandoned)]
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


# ---- the global blocks ----------------------------------------------------------------


def fixture_segments(path: Path) -> None:
    """Overture-shaped segments: rail main lines, a tram, an unflagged and an abandoned `unknown`, and a road."""
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    rows = [  # id, subtype, class, flag, x0, y0, x1, y1
        ("in", "rail", "standard_gauge", None, 21, -29, 22, -28),
        ("tram", "rail", "tram", None, 21, -29, 22, -28),
        ("bare", "rail", "unknown", None, 21, -29, 22, -28),
        ("old", "rail", "unknown", "is_abandoned", 23, -27, 24, -27),
        ("road", "road", "primary", None, 21, -29, 22, -28),
        ("across", "rail", "narrow_gauge", None, 29, -25, 32, -25),  # centre 30.5°E: the next block
        ("beside", "rail", "standard_gauge", None, 31, -25, 33, -25),  # wholly in the next block
    ]
    values = ", ".join(
        f"('{i}', '{st}', '{c}', {f'[{{values: [{chr(39)}{f}{chr(39)}], between: NULL::DOUBLE[]}}]' if f else 'NULL'}, "
        f"{x0}, {y0}, {x1}, {y1})"
        for i, st, c, f, x0, y0, x1, y1 in rows
    )
    con.execute(f"""
        COPY (
            SELECT id, subtype, class, rail_flags::STRUCT("values" VARCHAR[], "between" DOUBLE[])[] AS rail_flags,
                   {{'primary': id}} AS names,
                   [{{'dataset': 'OpenStreetMap', 'record_id': 'w1@2'}}] AS sources,
                   {{'xmin': least(x0, x1)::FLOAT, 'xmax': greatest(x0, x1)::FLOAT,
                     'ymin': least(y0, y1)::FLOAT, 'ymax': greatest(y0, y1)::FLOAT}} AS bbox,
                   ST_MakeLine(ST_Point(x0, y0), ST_Point(x1, y1)) AS geometry
            FROM (VALUES {values}) t(id, subtype, class, rail_flags, x0, y0, x1, y1)
        ) TO '{path}' (FORMAT parquet)
    """)


def test_seed_block_keeps_main_lines_and_flagged_unknown_by_centre(tmp_path):
    seed = load("seed")
    source = tmp_path / "segments.parquet"
    fixture_segments(source)
    con = seed.roads_seed.connect()
    record = seed.write_block(con, f"read_parquet('{source}')", (20.0, -30.0, 30.0, -20.0), tmp_path / "30S_020E.parquet")
    assert record["rows"] == 2
    assert record["by_class"] == {"standard_gauge": 1, "unknown": 1}
    assert record["by_flag"] == {"is_abandoned": 1}
    ids = {r[0] for r in con.execute(f"SELECT id FROM read_parquet('{tmp_path / '30S_020E.parquet'}')").fetchall()}
    assert ids == {"in", "old"}
    nxt = seed.write_block(con, f"read_parquet('{source}')", (30.0, -30.0, 40.0, -20.0), tmp_path / "30S_030E.parquet")
    assert nxt["rows"] == 2  # across and beside


def test_sprout_reads_neighbour_rows_that_reach_the_block(tmp_path):
    seed = load("seed")
    source = tmp_path / "segments.parquet"
    fixture_segments(source)
    con = seed.roads_seed.connect()
    paths = []
    for name, bounds in (("30S_020E", (20.0, -30.0, 30.0, -20.0)), ("30S_030E", (30.0, -30.0, 40.0, -20.0))):
        dest = tmp_path / f"{name}.parquet"
        seed.write_block(con, f"read_parquet('{source}')", bounds, dest)
        paths.append(str(dest))
    rows = sprout.read_rows(con, sprout.rows_query(paths, (20.0, -30.0, 30.0, -20.0)))
    assert sorted(cls for cls, _, _ in rows) == ["narrow_gauge", "standard_gauge", "unknown"]  # not `beside`
    assert [f for cls, f, _ in rows if cls == "unknown"] == [[{"values": ["is_abandoned"], "between": None}]]


def test_block_plan():
    batch = load("batch")
    plan = batch.make_plan("seed", "30S_020E,50N_010E")
    assert plan == {"kind": "seed", "groups": [["30S_020E"], ["50N_010E"]], "pilot": True}
    with pytest.raises(Exception):
        batch.make_plan("seed", "31S_020E")
    seeds = {b: {"rows": 0} for b in batch.blocks.all_blocks()}
    seeds["30S_020E"] = {"rows": 100}
    weights = batch.sprout_weights(seeds)
    assert weights["30S_020E"] == weights["20S_020E"] == 50_100  # the block and a neighbour
    assert weights["50N_010E"] == 0


# ---- the global archive ---------------------------------------------------------------


def test_shard_plan_covers_the_windows():
    plan = {s["id"]: s for s in tiles.shard_plan(["30S_020E", "00N_010E", "10S_010E"])}
    assert plan["5-18-18"]["sources"] == ["30S_020E"]  # Gauteng
    assert plan["5-17-15"]["sources"] == ["00N_010E"] and plan["5-17-16"]["sources"] == ["10S_010E"]  # Trans-Gabon
    assert all(s["z"] == 5 for s in plan.values())


def test_tile_plan_pilot_names_its_shards(monkeypatch):
    batch = load("batch")
    records = {b: {"bytes": 0} for b in batch.blocks.all_blocks()}
    records["30S_020E"]["bytes"] = 1
    monkeypatch.setattr(batch, "sprout_records", lambda: records)
    assert [s["id"] for s in batch.tile_plan("tiles", "5-18-18")["shards"]] == ["5-18-18"]
    with pytest.raises(SystemExit):
        batch.tile_plan("tiles", "5-18-18,5-17-10")  # 5-17-10 has no block with rail here


def test_archive_metadata_names_the_status_release_and_attribution():
    layer = tiles.shard_layer()
    meta = layer.metadata
    assert layer.name == "railways" and layer.top_zoom == 11 and layer.shard_zoom == 5
    assert {str(k): v for k, v in meta["status"].items()} == {"0": "none", "1": "abandoned", "2": "disused", "3": "working"}
    assert meta["release"] == "2026-10-21.0" and "OpenStreetMap" in meta["attribution"] and meta["licence"] == "ODbL-1.0"
    assert "status * 16 + shade" in meta["encoding"]
    assert layer.config["code"].startswith("railways-")  # a roads shard record is never taken for a railways one
