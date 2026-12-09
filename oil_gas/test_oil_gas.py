"""Tests for the Oil and Gas rules, the merge and the burns, on fixtures without network.

Run in its own pytest session: the Energy, Water and Mines folders also have a rules.py.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "roads"))
sys.path.append(str(HERE))

import rules  # noqa: E402
import seed as roads_seed  # noqa: E402


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"oil_gas_{name}", HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sprout = _load("sprout")


@pytest.fixture
def con():
    return roads_seed.connect()


def test_recipes_agree():
    assert rules.RANK == ("osm", "gem_accurate", "ogim", "gem")
    assert rules.PIPE_BITS == {"osm": 1, "gem": 2, "ogim": 4}
    assert list(rules.SITE_CODES) == list(rules.SITE_KINDS)  # the band codes follow the kinds' order
    assert rules.TILES["layers"]["wells"]["min_zoom"] == 9
    assert rules.SITES["tiles"]["path"] == rules.TILES["path"]


@pytest.mark.parametrize("status, kept, proposed", [
    ("operating", "operating", False), ("idled", "idle", False), ("construction", "construction", False),
    ("proposed", "proposed", True), ("cancelled", None, False), ("retired", None, False), ("shelved", None, False),
])
def test_gem_status(con, status, kept, proposed):
    case, is_proposed = rules.gem_status("s")
    assert con.execute(f"SELECT {case}, {is_proposed} FROM (SELECT ? AS s)", [status]).fetchone() == (kept, proposed)


@pytest.mark.parametrize("status, kept", [
    ("OPERATIONAL", "operating"), ("INACTIVE", "idle"), ("N/A", "unknown"), ("PERMITTING", "proposed"),
    ("ABANDONED", None),
])
def test_ogim_status(con, status, kept):
    case, _ = rules.ogim_status("s")
    assert con.execute(f"SELECT {case} FROM (SELECT ? AS s)", [status]).fetchone()[0] == kept


@pytest.mark.parametrize("fac_type, commodity, excluded", [
    ("NATURAL GAS DISTRIBUTION", "NATURAL GAS", True), ("WATER GATHERING PIPELINE", "N/A", True),
    ("N/A", "SALT WATER", True), ("CARBON DIOXIDE", "N/A", True), ("GAS GATHERING", "NATURAL GAS, GATHERING", False),
    ("FLOWLINE", "OIL-WELL EFFLUENT", False), ("N/A", "N/A", False),
])
def test_ogim_lines(con, fac_type, commodity, excluded):
    assert rules.is_excluded_ogim(fac_type, commodity) is excluded
    kept = con.execute(f"SELECT {rules.ogim_line_kept('f', 'c')} FROM (SELECT ? AS f, ? AS c)", [fac_type, commodity])
    assert kept.fetchone()[0] is (not excluded)


@pytest.mark.parametrize("tags, kind", [
    ({"man_made": "pipeline"}, "untagged"), ({"substance": "gas"}, "oil_gas"), ({"content": "water"}, "other"),
    ({"produce": "Gas"}, "oil_gas"), ({"substance": "sewage"}, "other"), (None, "untagged"),
])
def test_osm_kind(tags, kind):
    assert rules.osm_kind(tags) == kind


def test_osm_substance_sql(con):
    sql = rules.osm_substance("t")
    assert con.execute(f"SELECT {sql} FROM (SELECT MAP {{'content': 'Water'}} AS t)").fetchone()[0] == "water"
    assert con.execute(f"SELECT {sql} FROM (SELECT MAP {{'man_made': 'pipeline'}} AS t)").fetchone()[0] == ""


@pytest.mark.parametrize("value, year", [
    ("2025", 2025), ("1900-01-01", None), ("1987-05-02", 1987), ("N/A", None), (None, None), ("2031", None),
])
def test_year(con, value, year):
    assert con.execute(f"SELECT {rules.year_sql('v')} FROM (SELECT ?::VARCHAR AS v)", [value]).fetchone()[0] == year


def test_flare_since(con):
    cols = ", ".join(f"{v}::DOUBLE AS MMCF_{y}" for y, v in zip(rules.FLARE_YEARS, [0, 0, 0, 5.2] + [1] * 10))
    assert con.execute(f"SELECT {rules.flare_since_sql()} FROM (SELECT {cols})").fetchone()[0] == 2015


@pytest.mark.parametrize("a, b, apart", [(10, 20, 10), (5, 185, 0), (-80, 80, 20), (0, 90, 90), (170, -170, 20)])
def test_angle_apart(a, b, apart):
    assert rules.angle_apart(a, b) == pytest.approx(apart)


def _cand(con, rows):
    """A `cand` table in local metres: (id, source, rank, proposed, wkt)."""
    con.execute("""CREATE OR REPLACE TABLE cand (id BIGINT, source VARCHAR, source_id VARCHAR, fuel VARCHAR, kind VARCHAR,
        status VARCHAR, proposed BOOLEAN, name VARCHAR, owner VARCHAR, parent VARCHAR, since INTEGER,
        route_accuracy VARCHAR, gem_id VARCHAR, rank VARCHAR, g GEOMETRY)""")
    for i, (source, rank, proposed, wkt, name) in enumerate(rows, 1):
        con.execute("INSERT INTO cand VALUES (?, ?, ?, 'gas', 'other', 'operating', ?, ?, NULL, NULL, ?, NULL, ?, ?, "
                    "ST_GeomFromText(?))", [i, source, str(i), proposed, name, 2001 if source == "gem" else None,
                                            str(i) if source == "gem" else None, rank, wkt])


def _kept_m(con) -> dict:
    return dict(con.execute("SELECT source, round(sum(ST_Length(g))) FROM kept GROUP BY 1").fetchall())


def test_merge_cuts_parallel_keeps_crossing(con):
    _cand(con, [
        ("osm", "osm", False, "LINESTRING (0 0, 5000 0)", None),
        ("ogim", "ogim", False, "LINESTRING (0 200, 5000 200)", None),       # beside the OSM line: cut
        ("ogim", "ogim", False, "LINESTRING (2500 -3000, 2500 3000)", None),  # crosses it: kept whole
        ("ogim", "ogim", False, "LINESTRING (0 900, 5000 900)", None),       # parallel but 900 m off: kept
    ])
    sprout.merge(con)
    assert _kept_m(con) == {"osm": 5000, "ogim": 11000}
    assert con.execute("SELECT count(*) FROM kept WHERE source = 'ogim' AND ST_YMin(g) = 200").fetchone()[0] == 0


def test_merge_keeps_the_ends(con):
    # An OGIM line running on past the end of the OSM line keeps its far part. Pieces within MERGE_M of the OSM line's
    # end are cut too, so the kept part starts up to MERGE_M past it.
    _cand(con, [
        ("osm", "osm", False, "LINESTRING (0 0, 2000 0)", None),
        ("ogim", "ogim", False, "LINESTRING (0 100, 4000 100)", None),
    ])
    sprout.merge(con)
    ogim = con.execute("SELECT ST_XMin(g), ST_XMax(g) FROM kept WHERE source = 'ogim'").fetchall()
    assert len(ogim) == 1 and 2000 <= ogim[0][0] <= 2000 + rules.MERGE_M + rules.SEGMENT_M and ogim[0][1] == 4000


def test_merge_rank_and_proposed(con):
    _cand(con, [
        ("gem", "gem_accurate", False, "LINESTRING (0 0, 5000 0)", "Trunk"),
        ("ogim", "ogim", False, "LINESTRING (0 150, 5000 150)", None),
        ("gem", "gem", False, "LINESTRING (0 -300, 5000 -300)", "Schematic"),
        ("gem", "gem", True, "LINESTRING (0 50, 5000 50)", "Planned"),
    ])
    sprout.merge(con)
    # The accurate GEM line wins over OGIM, and OGIM is not there to cut the schematic GEM line, which the accurate
    # one cuts. The proposed line is not merged.
    assert _kept_m(con) == {"gem": 5000}
    assert con.execute("SELECT name FROM kept").fetchall() == [("Trunk",)]


def test_match_gem(con):
    _cand(con, [
        ("osm", "osm", False, "LINESTRING (0 0, 5000 0)", None),
        ("gem", "gem", False, "LINESTRING (0 200, 5000 200)", "Escravos"),
        ("ogim", "ogim", False, "LINESTRING (2500 -3000, 2500 3000)", None),
    ])
    sprout.merge(con)
    assert sprout.match_gem(con) == 1
    assert con.execute("SELECT source, name, gem_id, since, kind FROM kept ORDER BY source").fetchall() == [
        ("ogim", None, None, None, "other"), ("osm", "Escravos", "2", 2001, "transmission")]


def test_untagged_rule(con):
    _cand(con, [
        ("osm", "osm_untagged", False, "LINESTRING (0 0, 1000 0)", None),
        ("osm", "osm_untagged", False, "LINESTRING (0 20000, 1000 20000)", None),
        ("ogim", "ogim", False, "LINESTRING (0 4000, 1000 4000)", None),
    ])
    con.execute("CREATE OR REPLACE TABLE marks AS SELECT g FROM cand WHERE rank = 'ogim'")
    assert sprout.untagged_rule(con) == {"untagged": 2, "untagged_kept": 1}
    assert con.execute("SELECT id, rank FROM cand ORDER BY id").fetchall() == [(1, "osm"), (3, "ogim")]


def test_burn_sites_kind_order(con, tmp_path):
    bounds = (0.0, 0.0, 0.01, 0.01)
    con.execute("""CREATE TABLE s AS SELECT * FROM (VALUES ('well', ST_Point(0.00501, 0.00501)),
        ('flare', ST_Point(0.00502, 0.00502)), ('compressor', ST_Point(0.00101, 0.00101))) t(kind, geometry)""")
    order = " ".join(f"WHEN '{k}' THEN {i}" for i, k in enumerate(reversed(list(rules.SITE_CODES))))
    codes = " ".join(f"WHEN '{k}' THEN {c}" for k, c in rules.SITE_CODES.items())
    kind = sprout.burn(con, f"SELECT kind, geometry FROM s ORDER BY CASE kind {order} END", bounds,
                       f"CASE kind {codes} END", tmp_path, False)
    values = sorted(int(v) for v in np.unique(kind) if v)
    # The flare and the well share a cell: the flare comes first in the recipe's order, so it wins.
    assert values == [rules.SITE_CODES["compressor"], rules.SITE_CODES["flare"]]


def test_burn_lines_touch_every_cell(con, tmp_path):
    bounds = (0.0, 0.0, 0.01, 0.01)
    con.execute("CREATE TABLE l AS SELECT ST_GeomFromText('LINESTRING (0.0001 0.0001, 0.0099 0.0099)') AS geometry")
    mask = sprout.burn(con, "SELECT geometry FROM l", bounds, "1", tmp_path, True)
    # Rows run north to south, so the line is the anti-diagonal.
    assert mask.shape == (40, 40) and np.fliplr(mask).trace() == 40
