"""Water rules, dam match, burn and tile settings on fixtures, without network.

Run: python -m pytest water
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "roads"))
sys.path.insert(0, str(HERE))

import rules  # noqa: E402


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"water_{name}", HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sprout = load("sprout")
tiles = load("tiles")


@pytest.fixture
def con():
    import duckdb

    c = duckdb.connect()
    c.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    return c


def tables(con):
    """A Global Dam Watch dam and reservoir, an OpenStreetMap dam on it and one far off, an OpenStreetMap reservoir
    inside the Global Dam Watch one and one outside it, and one of each water work."""
    con.execute("""
        CREATE TABLE gdw_dams AS SELECT * FROM (VALUES
            (1, 'Hendrik Verwoerd', 'Gariep', 'Orange', 'South Africa', 1979, 88, 914, 294.063, 5673.8, -99.0, 'Irrigation',
             ST_Point(25.0, -30.0)),
            (2, '', '', '', '', -99, -99, -99, 0.2, -99.0, -99.0, '', ST_Point(25.5, -30.5))
        ) t(GDW_ID, DAM_NAME, RES_NAME, RIVER, COUNTRY, YEAR_DAM, DAM_HGT_M, DAM_LEN_M, AREA_SKM, CAP_MCM, POWER_MW, MAIN_USE, geometry);
        CREATE TABLE gdw_reservoirs AS SELECT 1 AS GDW_ID, 'Hendrik Verwoerd' AS DAM_NAME, 'Gariep' AS RES_NAME, 'Orange' AS RIVER,
            'South Africa' AS COUNTRY, 1979 AS YEAR_DAM, 88 AS DAM_HGT_M, 914 AS DAM_LEN_M, 294.063 AS AREA_SKM, 5673.8 AS CAP_MCM,
            -99.0 AS POWER_MW, 'Irrigation' AS MAIN_USE, ST_GeomFromText('POLYGON((25 -30, 25.2 -30, 25.2 -29.8, 25 -29.8, 25 -30))') AS geometry;
        CREATE TABLE infra AS SELECT * FROM (VALUES
            ('water', 'dam', 'Gariep Dam', 'w1', MAP {'operator': 'DWS'}, ST_GeomFromText('LINESTRING(25.001 -30.001, 25.003 -30.001)')),
            ('water', 'dam', NULL, 'w2', MAP {'a': 'b'}, ST_GeomFromText('LINESTRING(26 -31, 26.0002 -31)')),
            ('water', 'weir', NULL, 'w3', MAP {'a': 'b'}, ST_GeomFromText('LINESTRING(26.1 -31, 26.1002 -31)')),
            ('utility', 'pipeline', NULL, 'w4', MAP {'substance': 'water', 'location': 'underground'}, ST_GeomFromText('LINESTRING(26.2 -31, 26.21 -31)')),
            ('utility', 'pipeline', NULL, 'w5', MAP {'substance': 'gas'}, ST_GeomFromText('LINESTRING(26.3 -31, 26.31 -31)')),
            ('utility', 'pipeline', NULL, 'w6', MAP {'a': 'b'}, ST_GeomFromText('LINESTRING(26.4 -31, 26.41 -31)')),
            ('utility', 'water_tower', NULL, 'n7', MAP {'a': 'b'}, ST_Point(26.5, -31))
        ) t(subtype, class, name, osm_id, source_tags, geometry);
        CREATE TABLE water AS SELECT * FROM (VALUES
            ('reservoir', 'reservoir', NULL, 'w10', MAP {'a': 'b'}, ST_GeomFromText('POLYGON((25.05 -29.95, 25.06 -29.95, 25.06 -29.94, 25.05 -29.95))')),
            ('reservoir', 'reservoir', 'Farm dam', 'w11', MAP {'a': 'b'}, ST_GeomFromText('POLYGON((26 -31, 26.001 -31, 26.001 -30.999, 26 -31))')),
            ('canal', 'canal', 'Orange-Riet', 'w12', MAP {'usage': 'irrigation'}, ST_GeomFromText('LINESTRING(24.6 -29.4, 24.7 -29.4)')),
            ('canal', 'ditch', NULL, 'w13', MAP {'a': 'b'}, ST_GeomFromText('LINESTRING(24.6 -29.5, 24.7 -29.5)')),
            ('wastewater', 'sewage', NULL, 'w14', MAP {'a': 'b'}, ST_GeomFromText('POLYGON((24 -29, 24.001 -29, 24.001 -28.999, 24 -29))')),
            ('water', 'wastewater', NULL, 'w15', MAP {'a': 'b'}, ST_GeomFromText('POLYGON((24.1 -29, 24.101 -29, 24.101 -28.999, 24.1 -29))'))
        ) t(subtype, class, name, osm_id, source_tags, geometry);
    """)


def dams(con) -> list[dict]:
    tables(con)
    rows = con.execute(f"SELECT * EXCLUDE (geometry) FROM ({rules.dams_query('infra', 'water', 'gdw_dams', 'gdw_reservoirs')}) ORDER BY kind, source, gdw_id, osm_id").fetchall()
    names = [d[0] for d in con.description]
    return [dict(zip(names, r)) for r in rows]


def test_the_dam_card_takes_the_osm_name_and_drops_missing_values(con):
    gariep, blank = [r for r in dams(con) if r["kind"] == "dam" and r["source"] == "gdw"]
    assert (gariep["name"], gariep["alt_name"], gariep["reservoir"], gariep["height_m"]) == ("Gariep Dam", "Hendrik Verwoerd", "Gariep", 88)
    assert gariep["power_mw"] is None
    assert blank["name"] is None and blank["year"] is None and blank["capacity_mcm"] is None and blank["main_use"] is None


def test_every_osm_dam_is_kept_and_a_matched_one_points_at_its_gdw_dam(con):
    osm = {r["osm_id"]: r for r in dams(con) if r["kind"] == "dam" and r["source"] == "osm"}
    assert set(osm) == {"w1", "w2"}
    assert osm["w1"]["gdw_id"] == 1 and osm["w2"]["gdw_id"] is None


def test_an_osm_reservoir_inside_a_gdw_reservoir_is_dropped_and_a_small_one_kept(con):
    reservoirs = [r for r in dams(con) if r["kind"] == "reservoir"]
    assert [(r["source"], r["osm_id"]) for r in reservoirs] == [("gdw", None), ("osm", "w11")]


@pytest.mark.parametrize("tags, kept", [({"substance": "water"}, True), ({"substance": "sewage", "location": "underground"}, True),
                                        ({"substance": "gas"}, False), ({}, False), (None, False)])
def test_a_pipeline_is_kept_when_it_carries_water(tags, kept):
    assert rules.is_kept_pipeline(tags) is kept


def test_the_works_query_keeps_canals_weirs_water_pipelines_and_wastewater(con):
    tables(con)
    rows = con.execute(f"SELECT kind, name, usage, location, osm_id FROM ({rules.works_query('infra', 'water')}) ORDER BY osm_id").fetchall()
    assert rows == [("canal", "Orange-Riet", "irrigation", None, "w12"), ("wastewater", None, None, None, "w14"),
                    ("wastewater", None, None, None, "w15"), ("weir", None, None, None, "w3"),
                    ("pipeline", None, "water", "underground", "w4")]


def test_the_burn_values_put_dams_over_reservoirs_and_wastewater_highest():
    assert rules.DAM_VALUES == {"reservoir": 1, "dam": 2}
    assert rules.WORK_VALUES == {"canal": 1, "weir": 2, "pipeline": 3, "wastewater": 4}


def test_the_burn_marks_reservoir_cells_and_the_dam_line_over_them(con, tmp_path, monkeypatch):
    monkeypatch.setattr(sprout, "DATA", tmp_path)
    bounds = (0.0, 0.0, 0.01, 0.01)  # 40 × 40 cells
    features = tmp_path / "f.parquet"
    con.execute(f"""
        COPY (SELECT * FROM (VALUES
            (1, ST_GeomFromText('POLYGON((0.001 0.001, 0.009 0.001, 0.009 0.009, 0.001 0.009, 0.001 0.001))')),
            (2, ST_GeomFromText('LINESTRING(0.001 0.005, 0.009 0.005)')),
            (2, ST_Point(0.00999, 0.00001))
        ) t(value, geometry)) TO '{features}' (FORMAT parquet)
    """)
    areas, lines = tmp_path / "a.fgb", tmp_path / "l.fgb"
    assert sprout.burn_file(con, features, False, areas) == 2
    assert sprout.burn_file(con, features, True, lines) == 1
    values = np.maximum(sprout.burn(areas, bounds, False), sprout.burn(lines, bounds, True))
    counts = np.bincount(values.ravel(), minlength=3)
    assert counts[1] == 32 * 32 - 32  # the reservoir's cells, less the dam row across it
    assert counts[2] == 32 + 1  # the dam line crosses 32 cells, the dam point marks its own
    assert values[39, 39] == 2


def test_an_empty_pass_burns_nothing(con, tmp_path):
    features = tmp_path / "f.parquet"
    con.execute(f"COPY (SELECT 1 AS value, ST_Point(0.001, 0.001) AS geometry) TO '{features}' (FORMAT parquet)")
    assert sprout.burn_file(con, features, True, tmp_path / "l.fgb") == 0
    assert not sprout.burn(tmp_path / "l.fgb", (0.0, 0.0, 0.01, 0.01), True).any()


def test_the_tile_zooms_come_from_the_recipes():
    assert (tiles.MIN_ZOOM, tiles.MAX_ZOOM, tiles.POINT_MAX_ZOOM, tiles.OSM_DAM_MIN_ZOOM, tiles.WORKS_MIN_ZOOM) == (2, 13, 9, 7, 6)


def test_low_zoom_features_carry_little_and_matched_osm_dams_have_no_dot(con, tmp_path, monkeypatch):
    monkeypatch.setattr(tiles, "DATA", tmp_path)
    (tmp_path / "features").mkdir()
    tables(con)
    con.execute(f"COPY (SELECT * FROM ({rules.dams_query('infra', 'water', 'gdw_dams', 'gdw_reservoirs')})) "
                f"TO '{tmp_path / 'features' / 'dams-t.parquet'}' (FORMAT parquet)")
    con.execute(f"COPY (SELECT * FROM ({rules.works_query('infra', 'water')})) "
                f"TO '{tmp_path / 'features' / 'water-works-t.parquet'}' (FORMAT parquet)")
    out = list(tiles.features("t"))
    dots = [f for f in out if f["tippecanoe"]["layer"] == "dams" and f["geometry"]["type"] == "Point"
            and f["tippecanoe"]["maxzoom"] == tiles.POINT_MAX_ZOOM]
    assert sorted((f["properties"].get("name") or "", f["tippecanoe"]["minzoom"]) for f in dots) == [("", 2), ("", 7), ("Gariep Dam", 2)]
    matched = [f for f in out if f["properties"].get("gdw_id") == 1 and f["properties"]["source"] == "osm"]
    assert [f["properties"] for f in matched] == [{"source": "osm", "gdw_id": 1}]
    low = [f for f in out if f["tippecanoe"]["maxzoom"] == tiles.POINT_MAX_ZOOM]
    assert all(set(f["properties"]) <= {"source", "name", "area_km2", "kind"} for f in low)
    assert {f["tippecanoe"]["minzoom"] for f in out if f["tippecanoe"]["layer"] == "works"} == {6, 10}


def test_the_archive_names_both_sources(tmp_path):
    args = tiles.tippecanoe_args(tmp_path / "in.geojsons", tmp_path / "out.pmtiles")
    attribution = args[args.index("-A") + 1]
    assert "Global Dam Watch v1.0" in attribution and "OpenStreetMap" in attribution
    assert "-r1" in args and args[args.index("-z") + 1] == "13"


def test_the_recipes_load_from_a_json_copy(tmp_path):
    copy = tmp_path / "dams-2026-10-v1.json"
    copy.write_text(json.dumps({"id": "x"}))
    assert rules.load_recipe(tmp_path / "dams-2026-10-v1.yaml") == {"id": "x"}
