"""The Mines rules and burn on fixtures, without network.

Run: python -m pytest mines   (in its own session: energy/, water/ and mines/ each have a rules.py)
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "roads"))  # roads/seed.py and roads/sprout.py ahead of mines/seed.py

import rules  # noqa: E402  mines/rules.py (roads/ has none)
import seed as roads_seed  # noqa: E402

_spec = importlib.util.spec_from_file_location("mines_sprout", HERE / "sprout.py")
sprout = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sprout)


@pytest.fixture
def con():
    return roads_seed.connect()


def landuse(rows) -> str:
    values = ", ".join(
        f"('{cls}', {repr(name) if name else 'NULL'}, MAP {{{', '.join(f'{k!r}: {v!r}' for k, v in tags.items())}}}::MAP(VARCHAR, VARCHAR), "
        f"'w{i}', ST_GeomFromText('{wkt}'))"
        for i, (cls, name, tags, wkt) in enumerate(rows)
    )
    return f"(SELECT * FROM (VALUES {values}) t(class, name, source_tags, osm_id, geometry))"


SQUARE = "POLYGON((0 0, 0 0.001, 0.001 0.001, 0.001 0, 0 0))"


def groups(con, rows):
    q = rules.osm_query(landuse(rows)).replace("SELECT id, ", "SELECT NULL AS id, ")
    return [g for (g,) in con.execute(f"SELECT osm_group FROM ({q}) ORDER BY osm_id").fetchall()]


def test_osm_groups_follow_tags_then_names(con):
    rows = [
        ("quarry", "Middelburg Colliery", {}, SQUARE),
        ("landfill", None, {"landfill:waste": "tailings"}, SQUARE),
        ("landfill", "Duvha Ash Disposal", {}, SQUARE),
        ("landfill", "Coal Discard Facility", {}, SQUARE),
        ("landfill", None, {"landfill:waste": "ash"}, SQUARE),
        ("landfill", "Municipal tip", {}, SQUARE),
        ("landfill", None, {}, SQUARE),
    ]
    assert groups(con, rows) == ["quarry", "mine_waste", "ash", "mine_waste", "ash", "landfill", "landfill"]


def test_other_land_use_and_points_are_left_out(con):
    rows = [("farmland", None, {}, SQUARE), ("quarry", None, {}, "POINT(0 0)"), ("landfill", None, {}, SQUARE)]
    assert groups(con, rows) == ["landfill"]


def periods(**damage) -> str:
    cols = ", ".join(f"{damage.get(p, 0.0)} AS damage_area_km2_{p}" for p, _ in rules.PERIODS)
    return f"SELECT {rules.since_sql()} FROM (SELECT {cols})"


def test_since_is_the_first_period_holding_a_tenth_of_the_damage(con):
    # A speck in 1996-2000 does not date the mine; the 2008 start does.
    assert con.execute(periods(**{"1996_2000": 0.01, "2007": 0.05, "2008": 0.6, "2015": 1.0})).fetchone()[0] == 2008
    assert con.execute(periods(**{"1985_1990": 0.3, "2010": 0.3})).fetchone()[0] == 1990
    assert con.execute(periods()).fetchone()[0] is None


def test_sources_and_since_bands_on_a_fixture(con, tmp_path):
    bounds = (0.0, 0.0, 0.005, 0.005)
    rows = [
        # Tang and Xu over the same cells, both dated 2008 (Tang takes the year of the Xu polygon it meets).
        ("tang", "mine", 2008, "POLYGON((0 0, 0 0.002, 0.002 0.002, 0.002 0, 0 0))"),
        ("xu", "mine", 2008, "POLYGON((0 0, 0 0.002, 0.002 0.002, 0.002 0, 0 0))"),
        ("xu", "mine", 1995, "POLYGON((0.001 0.001, 0.001 0.003, 0.003 0.003, 0.003 0.001, 0.001 0.001))"),
        ("osm", "ash", None, "POLYGON((0.004 0.004, 0.004 0.005, 0.005 0.005, 0.005 0.004, 0.004 0.004))"),
    ]
    values = ", ".join(f"('{s}', '{k}', {y if y else 'NULL'}::INTEGER, ST_GeomFromText('{w}'))" for s, k, y, w in rows)
    features = f"(SELECT * FROM (VALUES {values}) t(source, kind, since, geometry))"
    sources, since = sprout.burn_features(con, features, bounds, tmp_path)
    assert sources.shape == since.shape == (20, 20)
    # Row 0 is the north edge; y 0.0005 is row 18, x 0.0005 column 2.
    assert sources[18, 2] == 1 | 2 and since[18, 2] == 2008 - 1900
    assert sources[14, 10] == 2 and since[14, 10] == 1995 - 1900  # only the 1995 polygon
    assert sources[13, 6] == 1 | 2 and since[13, 6] == 1995 - 1900  # both Xu polygons: the earliest wins
    assert sources[1, 18] == 16 and since[1, 18] == 0  # undated ash dump
    assert sources[0, 10] == 0 and since[0, 10] == 0


def test_bits_cover_every_source_and_group_once():
    assert sorted(rules.BITS.values()) == [1, 2, 4, 8, 16, 32]
    assert {k for _, k in rules.BITS if k} == set(rules.OSM_GROUPS)


_bspec = importlib.util.spec_from_file_location("mines_batch", HERE / "batch.py")
batch = importlib.util.module_from_spec(_bspec)
_bspec.loader.exec_module(batch)


def test_a_pilot_plan_runs_each_block_as_its_own_task():
    plan = batch.make_plan("seed", "20S_020E,30S_020E")
    assert plan == {"kind": "seed", "groups": [["20S_020E"], ["30S_020E"]], "pilot": True}


def test_the_sprout_weights_count_neighbours_and_skip_empty_blocks():
    seeds = {"20S_020E": {"rows": 1000}}
    weights = batch.sprout_weights(seeds)
    assert weights["20S_020E"] == 1000 + 200_000
    assert weights["10S_020E"] == 1000 + 200_000  # a neighbour reads it
    assert weights["40N_000E"] == 0


def test_the_neighbour_filter_keeps_rows_that_reach_the_block(con, tmp_path):
    path = tmp_path / "seed.parquet"
    con.execute(f"""COPY (SELECT * FROM (VALUES
        ('in', {{'xmin': 21.0, 'ymin': -15.0, 'xmax': 21.1, 'ymax': -14.9}}),
        ('reaches', {{'xmin': 19.5, 'ymin': -15.0, 'xmax': 20.0005, 'ymax': -14.9}}),
        ('away', {{'xmin': 18.0, 'ymin': -15.0, 'xmax': 19.0, 'ymax': -14.9}})) t(name, bbox)) TO '{path}' (FORMAT parquet)""")
    kept = con.execute(f"SELECT name FROM {batch.neighbour_filter([str(path)], (20.0, -20.0, 30.0, -10.0))} ORDER BY 1").fetchall()
    assert kept == [("in",), ("reaches",)]


def test_a_footprint_takes_the_year_of_a_xu_polygon_in_another_block(con):
    # The Tang footprint's centre is in 20S_020E; the Xu polygon it meets is centred across the line, in 20S_030E.
    tang = "(SELECT 1 AS OBJECTID, ST_GeomFromText('POLYGON((29.9 -15, 29.9 -14.9, 30.05 -14.9, 30.05 -15, 29.9 -15))') AS geometry)"
    xu_all = "(SELECT 7 AS Row, 1 AS status, 2008 AS since, ST_GeomFromText('POLYGON((30 -15, 30 -14.9, 30.3 -14.9, 30.3 -15, 30 -15))') AS geometry)"
    xu_block = "(SELECT * FROM " + xu_all + " WHERE false)"
    landuse = ("(SELECT NULL::VARCHAR AS id, NULL::VARCHAR AS subtype, NULL::VARCHAR AS class, NULL::VARCHAR AS name, "
               "NULL::VARCHAR AS osm_id, NULL::MAP(VARCHAR, VARCHAR) AS source_tags, NULL::GEOMETRY AS geometry WHERE false)")
    rows = con.execute(f"SELECT source, since FROM ({sprout.features_query(tang, xu_block, landuse, xu_all=xu_all)})").fetchall()
    assert rows == [("tang", 2008)]


# ---- tiles (task 03) ----------------------------------------------------------------

tiles = batch.tiles_module()


def box(x0, y0, x1, y1) -> str:
    return f"POLYGON(({x0} {y0}, {x0} {y1}, {x1} {y1}, {x1} {y0}, {x0} {y0}))"


def seed_file(con, path: Path, rows) -> Path:
    """rows: (source, kind, since, name, operator, resource, wkt)."""
    values = ", ".join(
        f"('{s}', '{k}', {'NULL' if y is None else y}::INTEGER, {repr(n) if n else 'NULL'}, {repr(o) if o else 'NULL'}, "
        f"{repr(r) if r else 'NULL'}, ST_GeomFromText('{w}'))" for s, k, y, n, o, r, w in rows)
    con.execute(f"COPY (SELECT * FROM (VALUES {values}) t(source, kind, since, name, operator, resource, geometry)) "
                f"TO '{path}' (FORMAT parquet)")
    return path


# A: a Xu mine from 2005. B: an undated OpenStreetMap dump inside it. C: a Tang mine from 2010 overlapping A's east
# side. D: an undated quarry on its own. E: a quarry touching D along an edge only.
MINE = [
    ("xu", "mine", 2005, None, None, None, box(0, 0, 0.002, 0.002)),
    ("osm", "mine_waste", None, "Dump", "Op Co", None, box(0.0005, 0.0005, 0.0015, 0.0015)),
    ("tang", "mine", 2010, None, None, None, box(0.0015, 0, 0.0025, 0.002)),
    ("osm", "quarry", None, "Q", None, "granite", box(0.01, 0.01, 0.011, 0.011)),
    ("osm", "quarry", None, None, None, None, box(0.011, 0.01, 0.012, 0.011)),
]


@pytest.fixture
def merged(tmp_path):
    con = tiles.connect()
    tiles.load(con, f"read_parquet('{seed_file(con, tmp_path / 'seed.parquet', MINE)}')")
    homes = tiles.cluster(con)
    return con, [c for cs in homes.values() for c in cs]


def test_overlapping_footprints_form_one_cluster_and_touching_ones_do_not(merged):
    con, clusters = merged
    assert len(clusters) == 3
    features = list(tiles.merged_features(con, clusters))
    dots = [f for f in features if f["geometry"]["type"] == "Point"]
    assert len(dots) == 3  # one dot per cluster


def test_parts_split_by_earliest_year_and_by_kind(merged):
    con, clusters = merged
    tiles.parts(con, clusters)
    parts = con.execute("""SELECT since, kind, sources, round(ST_Area(geometry) * 1e6, 3)
        FROM m_parts WHERE kind <> 'quarry' ORDER BY since, kind""").fetchall()
    # The dump is its own part, dated 2005 by the Xu mine around it, with both sources' bits (xu 2 + osm mine waste 8).
    # The rest of A is mine from 2005, with Tang's bit where C overlaps it; C beyond A is mine from 2010, Tang only.
    assert [(y, k, b) for y, k, b, _ in parts] == [(2005, "mine", 3), (2005, "mine_waste", 10), (2010, "mine", 1)]
    assert [a for *_, a in parts] == pytest.approx([3.0, 1.0, 1.0], rel=0.02)  # in 1e-6 square degrees
    undated = con.execute("SELECT since, sources FROM m_parts WHERE kind = 'quarry' ORDER BY sources").fetchall()
    assert undated == [(None, 4), (None, 4)]  # undated only where no dated footprint covers


def test_the_dot_takes_the_largest_part_kind_and_the_cluster_card(merged):
    con, clusters = merged
    features = list(tiles.merged_features(con, clusters))
    mine_dot = next(f for f in features if f["geometry"]["type"] == "Point" and f["properties"]["sources"] == 11)
    assert mine_dot["properties"] == {"sources": 11, "kind": "mine", "since": 2005}
    x, y = mine_dot["geometry"]["coordinates"]
    assert 0 <= x <= 0.002 and 0 <= y <= 0.002  # on A less the dump, the largest part
    cards = [f for f in features if f["tippecanoe"]["minzoom"] == 10]
    plain = [f for f in features if f["tippecanoe"]["minzoom"] == 8]
    assert len(cards) == len(plain) == 5  # three mine parts and two quarries
    assert all(set(f["properties"]) <= {"sources", "kind", "since"} for f in plain)  # the card only from zoom 10
    dump = next(f for f in cards if f["properties"]["kind"] == "mine_waste")
    assert dump["properties"]["names"] == "Dump" and dump["properties"]["operators"] == "Op Co"
    assert dump["properties"]["area_km2"] == pytest.approx(5 * 111.32 * 110.57 * 1e-6, rel=0.02)  # the whole cluster
    assert [f["tippecanoe"]["maxzoom"] for f in (mine_dot, plain[0], cards[0])] == [7, 9, 13]


def test_a_cluster_crossing_a_block_edge_is_written_once(con, tmp_path):
    import io

    # X is centred in 20S_020E, Y in 20S_030E; their cluster's bbox centre (30.0005°E) is in 20S_030E.
    west = seed_file(con, tmp_path / "20S_020E.parquet", [("xu", "mine", 2001, None, None, None, box(29.999, -15, 30.0005, -14.999))])
    east = seed_file(con, tmp_path / "20S_030E.parquet", [("tang", "mine", None, None, None, None, box(30.0, -15, 30.002, -14.999))])
    written = {}
    for block in ("20S_020E", "20S_030E"):
        handle = io.StringIO()
        written[block] = batch.write_features(tiles.connect(), tiles, [str(west), str(east)], {block}, handle)["clusters"]
    assert written == {"20S_020E": 0, "20S_030E": 1}


def test_the_tiles_plan_is_every_seed_block_with_rows():
    seeds = {b: {"rows": 0} for b in batch.blocks.all_blocks()}
    seeds["20S_020E"] = {"rows": 2216}
    seeds["40N_000E"] = {"rows": 5}
    assert batch.tiles_plan(None, seeds) == {"kind": "tiles", "blocks": ["40N_000E", "20S_020E"], "pilot": False}
    assert batch.tiles_plan("20S_020E,30S_020E")["blocks"] == ["20S_020E", "30S_020E"]
    del seeds["10S_020E"]
    with pytest.raises(SystemExit):
        batch.tiles_plan(None, seeds)


def test_a_pilot_archive_goes_to_scratch_and_the_full_one_to_the_recipe():
    assert batch.tiles_dest({"blocks": ["20S_020E"], "pilot": True}).startswith(batch.scratch())
    assert batch.tiles_dest({"blocks": [], "pilot": False}) == "gs://nature-watch-tiles/mines/2026-10/v1/mines.pmtiles"


def test_the_archive_metadata_names_the_layer_zooms_and_every_source():
    args = tiles.tippecanoe_args(Path("in.geojsons"), Path("out.pmtiles"))
    assert args[args.index("-n") + 1] == "mines"
    assert (args[args.index("-Z") + 1], args[args.index("-z") + 1]) == ("2", "13")
    attribution = args[args.index("-A") + 1]
    for source in ("Tang and Werner 2023", "Xu et al. 2026", "OpenStreetMap contributors"):
        assert source in attribution


def test_a_full_run_refuses_an_archive_extended_past_its_max_zoom(monkeypatch, tmp_path):
    import pyramid

    monkeypatch.setattr(pyramid, "read_archive", lambda _: [((z, 0, 0), b"x") for z in range(2, 15)])
    with pytest.raises(SystemExit, match="past 13"):
        batch.rb.publish_vector(tmp_path / "a.pmtiles", "gs://nowhere/a.pmtiles", False, 2, 13, exact_max=True)
