"""The dam model, barrier rule and source matches on fixtures, without network.

Run: python -m pytest dams   (in its own session: energy/, water/ and mines/ each have a rules.py)
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

import barrier  # noqa: E402
import match  # noqa: E402
import model  # noqa: E402


@pytest.fixture()
def con():
    return model.connect()


def shapes(con, rows: str):
    """The dam model's shapes for fixture features given as a VALUES list."""
    features = f"""(SELECT kind, source, gdw_id, osm_id, name, NULL AS alt_name, NULL AS reservoir, NULL AS start_date,
                           shown, ST_GeomFromText(wkt) AS geometry
                    FROM (VALUES {rows}) t(kind, source, gdw_id, osm_id, name, shown, wkt))"""
    return {r[0]: r[1] for r in con.execute(
        f"SELECT coalesce(osm_id, role || ':' || gdw_id), dam_id FROM ({model.ids_query(features)})").fetchall()}


POND = "POLYGON((0 0, 0.01 0, 0.01 0.01, 0 0.01, 0 0))"
BIG = "POLYGON((0.02 0, 0.05 0, 0.05 0.03, 0.02 0.03, 0.02 0))"


def test_dam_id_reservoir_first(con):
    ids = shapes(con, f"""
        ('reservoir', 'osm', NULL, 'w1', 'Pond', NULL, '{POND}'),
        ('dam', 'osm', NULL, 'w2', NULL, 'own', 'LINESTRING(0 -0.00005, 0.01 -0.00005)'),
        ('dam', 'osm', NULL, 'w3', NULL, 'own', 'LINESTRING(0.01 0.0001, 0.01005 0.009)'),
        ('dam', 'osm', NULL, 'w4', NULL, 'own', 'LINESTRING(1 1, 1.01 1)')""")
    assert ids["w1"] == "osm:w1"
    assert ids["w2"] == "osm:w1" and ids["w3"] == "osm:w1"  # both walls of the pond (a saddle dam) share its id
    assert ids["w4"] == "osm:w4"  # a wall without water is its own dam


def test_dam_id_gdw_wins_through_a_matched_wall(con):
    ids = shapes(con, f"""
        ('reservoir', 'osm', NULL, 'w1', NULL, NULL, '{POND}'),
        ('dam', 'osm', 7, 'w2', NULL, 'matched', 'LINESTRING(0 -0.00005, 0.01 -0.00005)'),
        ('dam', 'gdw', 7, NULL, 'Big', 'point', 'POINT(0.005 -0.001)')""")
    assert ids["w1"] == "gdw:7" and ids["w2"] == "gdw:7" and ids["point:7"] == "gdw:7"


def test_wall_takes_the_largest_reservoir(con):
    ids = shapes(con, f"""
        ('reservoir', 'osm', NULL, 'w1', NULL, NULL, '{POND}'),
        ('reservoir', 'gdw', 9, NULL, 'Lake', NULL, '{BIG}'),
        ('dam', 'osm', NULL, 'w2', NULL, 'own', 'LINESTRING(0.01005 0.001, 0.01995 0.001)')""")
    assert ids["w2"] == "gdw:9"


def test_point_max_zoom():
    assert model.point_max_zoom(None, 0) == model.MAX_ZOOM  # no reservoir: the point stays
    assert model.point_max_zoom(1000, 0) == 9  # a large lake is seen as a fill from zoom 10
    tiny = model.point_max_zoom(0.001, 0)
    assert tiny == model.MAX_ZOOM
    mid = model.point_max_zoom(0.05, 0)
    assert 9 <= mid < model.MAX_ZOOM
    # the threshold at a zoom is where the side reaches POINT_PX pixels
    z = 11
    assert model.point_max_zoom(model.area_threshold_km2(z) * 0.9, 0) >= z
    assert model.point_max_zoom(model.area_threshold_km2(z) * 1.1, 0) < z


@pytest.mark.parametrize("gdw_type,instream,walls,crosses,expected", [
    ("Low Permeable Dam", "Instream", None, None, "partial"),
    ("Lock", "Instream", None, None, "partial"),
    ("Dam", "Offstream", None, None, "offstream"),
    ("Dam", "Instream", None, None, "full"),
    ("Lake Control Dam", "Instream", None, None, "full"),
    (None, None, True, None, "full"),  # an OpenStreetMap wall is built across the flow
    (None, None, False, True, "full"),  # a reservoir on a mapped stream
    (None, None, False, False, "unknown"),  # missing stream lines do not make a dam offstream
    (None, None, False, None, "unknown"),
])
def test_barrier(gdw_type, instream, walls, crosses, expected):
    assert barrier.classify(gdw_type, instream, walls, crosses) == expected


def test_norm_and_names():
    assert match.norm("Hartbeespoort Dam") == "hartbeespoort"
    assert match.norm("Barragem de Sobradinho") == "sobradinho"
    assert match.norm("Presa Álvaro Obregón") == "alvaro obregon"
    assert match.names_match("hartbeespoort", "hartbeespoort")
    assert match.names_match("nam theun 2", "nam theun")  # one inside the other
    assert match.names_match("vanderkloof", "vanderkloff")  # similar spelling
    assert not match.names_match("gariep", "vanderkloof")
    assert not match.names_match("", "gariep")


def test_year_of():
    assert match.year_of("1967-01-01T00:00:00Z") == 1967
    assert match.year_of("-0500-01-01T00:00:00Z") is None
    assert match.year_of("") is None
    assert match.number("http://www.wikidata.org/.well-known/genid/abc") is None
    assert match.number("33.5") == 33.5


def test_match_targets_tiers():
    from shapely.geometry import Point

    items = {
        "Q1": {"qid": "Q1", "point": Point(30.0, -25.0), "names": {"jones se"}},
        "Q2": {"qid": "Q2", "point": Point(31.0, -24.0), "names": {"other"}},
        "Q3": {"qid": "Q3", "point": Point(32.0, -24.0), "names": {"tagged"}},
    }
    targets = [
        {"dam_id": "osm:a", "names": {"jones se"}, "shapes": [Point(30.02, -25.0)], "anchors": []},  # ~2 km, named
        {"dam_id": "osm:b", "names": set(), "shapes": [Point(31.002, -24.0)], "anchors": [Point(31.002, -24.0)]},
        {"dam_id": "osm:c", "names": set(), "shapes": [Point(31.004, -24.0)], "anchors": [Point(31.004, -24.0)]},
        {"dam_id": "osm:d", "names": {"x"}, "shapes": [Point(10, 10)], "anchors": []},
        {"dam_id": "osm:e", "names": {"jones se"}, "shapes": [Point(30.2, -25.0)], "anchors": []},  # ~20 km: too far
    ]
    found = {m["dam_id"]: (m["qid"], m["tier"]) for m in match.match_targets(targets, items, {"osm:d": "Q3"})}
    assert found["osm:a"] == ("Q1", "name")
    assert found["osm:b"] == ("Q2", "near")  # the nearer unnamed dam takes the item
    assert "osm:c" not in found
    assert found["osm:d"] == ("Q3", "tag")
    assert "osm:e" not in found


def test_coord_template_and_rows(tmp_path, monkeypatch):
    assert match.coord_template("{{coord|23|6|30|S|30|7|48|E|name=Albasini Dam}}") == pytest.approx((30.13, -23.10833), abs=1e-4)
    assert match.coord_template("{{coord|-25.5|31.2}}") == (31.2, -25.5)
    (tmp_path / "wikipedia").mkdir()
    (tmp_path / "wikipedia" / "x.wikitext").write_text(
        "{| class=\"wikitable\"\n|-\n!Name\n!Year<br>completed\n!Wall<br>height\n!Map\n|-\n|[[Albasini Dam]]\n|1952<ref>x</ref>\n"
        "|34\n|{{coord|23|6|30|S|30|7|48|E}}\n|}\n")
    monkeypatch.setattr(match, "DATA", tmp_path)
    rows = match.wikipedia_rows("x")
    assert rows == [{"name": "Albasini Dam", "page": "Albasini Dam", "year": 1952, "height_m": 34.0,
                     "coord": pytest.approx((30.13, -23.10833), abs=1e-4)}]
