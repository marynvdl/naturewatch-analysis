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
    # Gariep has a Global Dam Watch reservoir, so its dot carries only `source` and its card is on the reservoir.
    # The unnamed OpenStreetMap wall borrows the name of the Farm dam water it touches.
    assert sorted((f["properties"].get("name") or "", f["tippecanoe"]["minzoom"]) for f in dots) == [("", 2), ("", 2), ("Farm dam", 7)]
    assert not [f for f in out if f["properties"].get("gdw_id") == 1 and f["tippecanoe"]["layer"] == "dams"
                and f["properties"]["source"] == "gdw"]
    card = [f["properties"] for f in out if f["tippecanoe"]["layer"] == "reservoirs" and f["properties"].get("gdw_id") == 1]
    assert [(c["name"], c["alt_name"], c["reservoir"], c["height_m"]) for c in card] == [("Gariep Dam", "Hendrik Verwoerd", "Gariep", 88)]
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


# ---- task 02: the global seed and the Batch block plan ----------------------------------


def test_the_seed_block_keeps_reservoirs_canals_and_wastewater_by_bbox_centre(con, tmp_path):
    seed = load("seed")
    con.execute("""
        CREATE TABLE overture AS SELECT * FROM (VALUES
            ('a', 'reservoir', 'reservoir', 'Lake', 5.0, 5.0),
            ('b', 'reservoir', 'basin', NULL, 5.0, 5.0),
            ('c', 'canal', 'canal', NULL, 5.0, 5.0),
            ('d', 'canal', 'ditch', NULL, 5.0, 5.0),
            ('e', 'wastewater', 'wastewater', NULL, 5.0, 5.0),
            ('f', 'water', 'wastewater', NULL, 5.0, 5.0),
            ('g', 'river', 'river', NULL, 5.0, 5.0),
            ('h', 'reservoir', 'reservoir', NULL, 10.5, 5.0),
            ('i', 'reservoir', 'reservoir', NULL, 9.9, 5.0)
        ) t(id, subtype, class, primary_name, x, y)
    """)
    source = """(SELECT id, subtype, class, {'primary': primary_name} AS names,
                 [{'dataset': 'OpenStreetMap', 'record_id': 'w' || id || '@3'}] AS sources, MAP {'a': 'b'} AS source_tags,
                 {'xmin': x - 0.2, 'ymin': y - 0.2, 'xmax': x + 0.2, 'ymax': y + 0.2} AS bbox, ST_Point(x, y) AS geometry
                 FROM overture)"""
    record = seed.write_block(con, source, (0, 0, 10, 10), tmp_path / "0N_000E.parquet")
    assert record["by_class"] == {"canal/canal": 1, "reservoir/basin": 1, "reservoir/reservoir": 2,
                                  "wastewater/wastewater": 1, "water/wastewater": 1}
    assert con.execute(f"SELECT osm_id FROM read_parquet('{tmp_path}/0N_000E.parquet') WHERE id = 'a'").fetchone() == ("wa",)
    assert seed.write_block(con, f"(SELECT * FROM {source} WHERE false)", (0, 0, 10, 10), tmp_path / "empty.parquet")["rows"] == 0
    assert not (tmp_path / "empty.parquet").exists()


def write_parquet(con, sql: str, dest: Path) -> str:
    con.execute(f"COPY ({sql}) TO '{dest}' (FORMAT parquet)")
    return str(dest)


def test_an_osm_reservoir_stored_in_the_block_is_matched_against_a_gdw_reservoir_beyond_it(con, tmp_path):
    """The OpenStreetMap reservoir spans the block edge at 10°E. The Global Dam Watch reservoir it meets lies wholly
    east of the edge, outside the block's padded bbox, and must still drop it."""
    bbox = "{'xmin': ST_XMin(geometry), 'ymin': ST_YMin(geometry), 'xmax': ST_XMax(geometry), 'ymax': ST_YMax(geometry)} AS bbox"
    water = write_parquet(con, f"""
        SELECT *, {bbox} FROM (SELECT 'r1' AS id, 'reservoir' AS subtype, 'reservoir' AS class, NULL::VARCHAR AS name,
            'w1' AS osm_id, MAP {{'a': 'b'}} AS source_tags,
            ST_GeomFromText('POLYGON((9.8 5, 10.3 5, 10.3 5.2, 9.8 5.2, 9.8 5))') AS geometry)""", tmp_path / "water.parquet")
    gdw_cols = ("1 AS GDW_ID, 'X' AS DAM_NAME, '' AS RES_NAME, '' AS RIVER, '' AS COUNTRY, -99 AS YEAR_DAM, -99 AS DAM_HGT_M, "
                "-99 AS DAM_LEN_M, 1.0 AS AREA_SKM, -99.0 AS CAP_MCM, -99.0 AS POWER_MW, '' AS MAIN_USE")
    reservoirs = write_parquet(con, f"""
        SELECT *, {bbox} FROM (SELECT {gdw_cols},
            ST_GeomFromText('POLYGON((10.2 5.05, 10.25 5.05, 10.25 5.1, 10.2 5.1, 10.2 5.05))') AS geometry)""",
        tmp_path / "reservoirs.parquet")
    barriers = write_parquet(con, f"SELECT *, {bbox} FROM (SELECT {gdw_cols}, ST_Point(10.22, 5.05) AS geometry)",
                             tmp_path / "barriers.parquet")
    gdw = {"barriers": barriers, "reservoirs": reservoirs}
    block = (0.0, 0.0, 10.0, 10.0)
    sources = sprout.block_sources(con, [], [water], gdw, block)
    kept = con.execute(f"SELECT kind FROM ({sprout.block_query('dams', sources)})").fetchall()
    assert kept == []  # the GDW reservoir and dam are east of the block; the OSM reservoir meets the reservoir
    sources["gdw_match"] = sources["gdw_reservoirs"]  # only the block's own reservoirs: the OSM one would wrongly stay
    assert con.execute(f"SELECT count(*) FROM ({sprout.block_query('dams', sources)})").fetchone()[0] == 1


def test_the_block_burn_keeps_the_higher_value_of_areas_and_lines(con, tmp_path):
    p = sprout.PIXEL
    x0, y0 = 20.0, -10.0
    bbox = "{'xmin': ST_XMin(geometry), 'ymin': ST_YMin(geometry), 'xmax': ST_XMax(geometry), 'ymax': ST_YMax(geometry)} AS bbox"
    water = write_parquet(con, f"""
        SELECT *, {bbox} FROM (SELECT 'r1' AS id, 'reservoir' AS subtype, 'reservoir' AS class, NULL::VARCHAR AS name,
            'w1' AS osm_id, MAP {{'a': 'b'}} AS source_tags,
            ST_GeomFromText('POLYGON(({x0} {y0}, {x0 + 4 * p} {y0}, {x0 + 4 * p} {y0 - 4 * p}, {x0} {y0 - 4 * p}, {x0} {y0}))') AS geometry)""",
        tmp_path / "water.parquet")
    infra = write_parquet(con, f"""
        SELECT *, {bbox} FROM (SELECT 'water' AS subtype, 'dam' AS class, NULL::VARCHAR AS name, 'w2' AS osm_id,
            MAP {{'a': 'b'}} AS source_tags,
            ST_GeomFromText('LINESTRING({x0 + 0.5 * p} {y0 - 1.5 * p}, {x0 + 3.5 * p} {y0 - 1.5 * p})') AS geometry)""",
        tmp_path / "infra.parquet")
    gdw_cols = ("1 AS GDW_ID, 'X' AS DAM_NAME, '' AS RES_NAME, '' AS RIVER, '' AS COUNTRY, -99 AS YEAR_DAM, -99 AS DAM_HGT_M, "
                "-99 AS DAM_LEN_M, 1.0 AS AREA_SKM, -99.0 AS CAP_MCM, -99.0 AS POWER_MW, '' AS MAIN_USE")
    far = "ST_GeomFromText('POLYGON((100 50, 100.1 50, 100.1 50.1, 100 50.1, 100 50))')"
    gdw = {"barriers": write_parquet(con, f"SELECT *, {bbox} FROM (SELECT {gdw_cols}, ST_Point(100, 50) AS geometry)", tmp_path / "b.parquet"),
           "reservoirs": write_parquet(con, f"SELECT *, {bbox} FROM (SELECT {gdw_cols}, {far} AS geometry)", tmp_path / "r.parquet")}
    bounds = (x0, y0 - 8 * p, x0 + 8 * p, y0)
    sources = sprout.block_sources(con, [infra], [water], gdw, bounds)
    written = {}
    record = sprout.burn_block(con, sources, bounds, tmp_path, lambda layer, local: written.setdefault(layer, local.stat().st_size))
    assert record["dams"]["by_value"] == {"reservoir": 12, "dam": 4}
    assert record["water-works"]["features"] == 0 and "water-works" not in written


def test_the_water_batch_plan_and_records(monkeypatch):
    batch = load("batch")
    assert batch.make_plan("seed", "10N_100E") == {"kind": "seed", "groups": [["10N_100E"]], "pilot": True}
    plan = batch.make_plan("seed", None)
    assert len(plan["groups"]) <= batch.TASKS and sum(map(len, plan["groups"])) == 648
    assert batch.sprout_object("water-works", "10N_100E", "tif").endswith("sprouts/water-works/2026-10/v1/blocks/10N_100E.tif")
    assert "/scratch/water/pilot/dams/" in batch.record_object("10N_100E", pilot=True)
    assert batch.rb.seed_object(batch.WATER, "10N_100E", "json").endswith("seeds/water/overture/2026-10-21.0/v3/10N_100E.json")
    assert batch.sprout_object("dams", "10N_100E", "tif").endswith("sprouts/dams/2026-10/v3/blocks/10N_100E.tif")
    assert batch.make_plan("sprout", "30S_030E", ["dams"])["layers"] == ["dams"]
    assert batch.plan_layers({"groups": []}) == ["dams", "water-works"]
    found = [("A", {"rows": 5, "by_subtype": {"power": 5}}), ("B", {"rows": 3, "by_subtype": {"utility": 1}})]
    assert [n for n, _ in batch.needed(found, infra=True)] == ["B"]
    assert [n for n, _ in batch.needed([("A", {"rows": 0}), ("B", {"rows": 2})], infra=False)] == ["B"]
    weights = batch.sprout_weights({"10N_100E": {"rows": 10}}, {"0N_000E": {"by_subtype": {"water": 3}}})
    assert weights["10N_100E"] == weights["20N_110E"] == 4_000_010 and weights["50N_050W"] == 0
    stac = batch.stac_recipe("dams")["source"]
    assert stac["licence"] == "CC-BY-4.0 AND ODbL-1.0" and "Global Dam Watch" in stac["attribution"]
    assert batch.stac_recipe("water-works") is batch.RECIPES["water-works"]
    vrt = batch.rb.vrt_text(batch.stac_recipe("dams"), [{"block": "10N_100E", "width": 40000, "height": 40000,
                                                          "transform": [100, 0.00025, 0, 20, 0, -0.00025], "bytes": 9}], ("kind",))
    assert "blocks/10N_100E.tif" in vrt and "<Description>kind</Description>" in vrt


# ---- task 03: the archive, block by block -----------------------------------------------

BBOX = "{'xmin': ST_XMin(geometry), 'ymin': ST_YMin(geometry), 'xmax': ST_XMax(geometry), 'ymax': ST_YMax(geometry)} AS bbox"
GDW_COLS = ("{id} AS GDW_ID, '{name}' AS DAM_NAME, '' AS RES_NAME, '' AS RIVER, '' AS COUNTRY, -99 AS YEAR_DAM, -99 AS DAM_HGT_M, "
            "-99 AS DAM_LEN_M, 1.0 AS AREA_SKM, -99.0 AS CAP_MCM, -99.0 AS POWER_MW, '' AS MAIN_USE")


def two_blocks(con, tmp_path):
    """Blocks 0N_000E and 0N_010E. A Global Dam Watch dam at 9.998°E, in the west block; the OpenStreetMap dam on it
    lies at 10.002°E, stored in the east block. A canal crosses the edge, stored in the west block."""
    def infra(name, rows):
        values = ", ".join(rows)
        return write_parquet(con, f"SELECT *, {BBOX} FROM (SELECT * FROM (VALUES {values}) t(subtype, class, name, osm_id, source_tags, geometry))",
                             tmp_path / f"infra-{name}.parquet")
    west = infra("west", ["('water', 'weir', NULL::VARCHAR, 'w9', MAP {'a': 'b'}, ST_GeomFromText('LINESTRING(5 5, 5.001 5)'))"])
    east = infra("east", ["('water', 'dam', 'Gariep Dam', 'w1', MAP {'a': 'b'}, ST_GeomFromText('LINESTRING(10.002 5, 10.003 5)'))"])
    water_w = write_parquet(con, f"""SELECT *, {BBOX} FROM (SELECT 'c1' AS id, 'canal' AS subtype, 'canal' AS class, 'Long canal' AS name,
        'w5' AS osm_id, MAP {{'a': 'b'}} AS source_tags, ST_GeomFromText('LINESTRING(9 5, 10.5 5)') AS geometry)""", tmp_path / "water-west.parquet")
    gdw = {"barriers": write_parquet(con, f"SELECT *, {BBOX} FROM (SELECT {GDW_COLS.format(id=1, name='Hendrik Verwoerd')}, ST_Point(9.998, 5.0) AS geometry)",
                                     tmp_path / "barriers.parquet"),
           "reservoirs": write_parquet(con, f"SELECT *, {BBOX} FROM (SELECT {GDW_COLS.format(id=1, name='Hendrik Verwoerd')}, "
                                       f"ST_GeomFromText('POLYGON((9.99 5.01, 9.997 5.01, 9.997 5.02, 9.99 5.02, 9.99 5.01))') AS geometry)",
                                       tmp_path / "reservoirs.parquet")}
    return west, east, water_w, gdw


def test_each_feature_is_written_once_and_a_dam_takes_the_osm_name_across_the_block_edge(con, tmp_path):
    west, east, water_w, gdw = two_blocks(con, tmp_path)
    out = {}
    for name, bounds, home, other, water in (("west", (0.0, 0.0, 10.0, 10.0), west, [east], water_w),
                                             ("east", (10.0, 0.0, 20.0, 10.0), east, [west], None)):
        sources = tiles.block_sources(con, bounds, home, other, water, gdw)
        rows = tiles.write_block_features(con, sources, tmp_path / f"dams-{name}.parquet", tmp_path / f"works-{name}.parquet")
        read = lambda f, cols: con.execute(f"SELECT {cols} FROM read_parquet('{f}') ORDER BY ALL").fetchall() if f.exists() else []  # noqa: E731
        dams = read(tmp_path / f"dams-{name}.parquet", "kind, source, name, alt_name, gdw_id")
        works = read(tmp_path / f"works-{name}.parquet", "kind, name")
        out[name] = (rows, dams, works)
    assert out["west"][1] == [("dam", "gdw", "Gariep Dam", "Hendrik Verwoerd", 1), ("reservoir", "gdw", "Gariep Dam", "Hendrik Verwoerd", 1)]
    assert out["west"][2] == [("canal", "Long canal"), ("weir", None)]
    assert out["east"][1] == [("dam", "osm", "Gariep Dam", None, 1)]  # matched to the dam across the edge
    assert out["east"][2] == [] and out["east"][0]["works"] == 0  # the canal belongs to the west block; no empty file


def test_the_tile_features_of_a_block_follow_the_window_rules(con, tmp_path):
    west, east, water_w, gdw = two_blocks(con, tmp_path)
    sources = tiles.block_sources(con, (10.0, 0.0, 20.0, 10.0), east, [west], None, gdw)
    tiles.write_block_features(con, sources, tmp_path / "d.parquet", tmp_path / "w.parquet")
    features = list(tiles.features_from(tmp_path / "d.parquet", tmp_path / "w.parquet", con))
    assert [(f["tippecanoe"]["layer"], f["properties"]) for f in features] == [("dams", {"source": "osm", "gdw_id": 1})]


def test_the_tiles_plan_and_archive_metadata(monkeypatch):
    batch = load("batch")
    assert batch.tiles_plan("10N_100E,30S_030E") == {"kind": "tiles", "blocks": ["10N_100E", "30S_030E"], "pilot": True}
    assert batch.tiles_dest(batch.tiles_plan("10N_100E,30S_030E")).endswith("scratch/water/tiles/pilot/water-10N_100E-30S_030E.pmtiles")
    assert batch.tiles_dest({"pilot": False, "blocks": []}) == "gs://nature-watch-tiles/water/2026-10/v3/water.pmtiles"
    monkeypatch.setattr(batch, "seed_records", lambda: {"0N_000E": {"rows": 3}})
    monkeypatch.setattr(batch, "infra_records", lambda: {"10N_010E": {"by_subtype": {"power": 4}}, "20N_020E": {"by_subtype": {"utility": 1}}})
    monkeypatch.setattr(batch, "gdw_home_blocks", lambda: {"30N_030E"})
    assert batch.tiles_plan(None)["blocks"] == [b for b in batch.blocks.all_blocks() if b in {"0N_000E", "20N_020E", "30N_030E"}]
    assert "-pilot-10n-100e-30s-030e-" in batch.job_name("tiles", "10N_100E,30S_030E")
    args = tiles.tippecanoe_args(Path("in.geojsons"), Path("out.pmtiles"))
    attribution = args[args.index("-A") + 1]
    assert "Global Dam Watch" in attribution and "OpenStreetMap" in attribution
    assert args[args.index("-Z") + 1] == "2" and args[args.index("-z") + 1] == "13"


# ---- task 03b: the water behind dams, and each card once ---------------------------------


def touch_tables(con):
    """An OpenStreetMap dam at 30°E 0°S, with polygons touching it (a pond, a water polygon, a river), a lake 1 km
    off, a water polygon that touches it inside a Global Dam Watch reservoir, and two lakes of about 120 km² that touch
    it, one named as a reservoir."""
    con.execute("""
        CREATE TABLE t_infra AS SELECT 'water' AS subtype, 'dam' AS class, 'Wall' AS name, 'w1' AS osm_id,
            MAP {'a': 'b'} AS source_tags, ST_GeomFromText('LINESTRING(30 0, 30.003 0)') AS geometry;
        CREATE TABLE t_water AS SELECT * FROM (VALUES
            ('p', 'pond', 'pond', 'w2', 'POLYGON((30 0.00005, 30.001 0.00005, 30.001 0.001, 30 0.00005))'),
            ('q', 'water', 'water', 'w3', 'POLYGON((30 -0.00005, 30.001 -0.00005, 30.001 -0.001, 30 -0.00005))'),
            ('r', 'river', 'river', 'w4', 'POLYGON((29.999 0, 30 0, 30 0.001, 29.999 0))'),
            ('s', 'lake', 'lake', 'w5', 'POLYGON((30 0.01, 30.001 0.01, 30.001 0.011, 30 0.01))'),
            ('t', 'water', 'water', 'w6', 'POLYGON((30.002 0.00002, 30.0022 0.00002, 30.0022 0.0001, 30.002 0.00002))'),
            ('u', 'lake', 'lake', 'w7', 'POLYGON((30.0026 -0.00005, 30.1026 -0.00005, 30.1026 -0.1, 30.0026 -0.1, 30.0026 -0.00005))'),
            ('v', 'lake', 'lake', 'w8', 'POLYGON((30.0026 0.00005, 30.1026 0.00005, 30.1026 0.1, 30.0026 0.1, 30.0026 0.00005))')
        ) t(id, subtype, class, osm_id, wkt);
        CREATE OR REPLACE TABLE t_water AS SELECT id, subtype, class,
            CASE id WHEN 'u' THEN 'Big Lake' WHEN 'v' THEN 'Embalse Grande' END AS name, osm_id, MAP {'a': 'b'} AS source_tags,
            ST_GeomFromText(wkt) AS geometry FROM t_water;
        CREATE TABLE t_gdw_dams AS SELECT 7 AS GDW_ID, 'Far' AS DAM_NAME, '' AS RES_NAME, '' AS RIVER, '' AS COUNTRY, -99 AS YEAR_DAM,
            -99 AS DAM_HGT_M, -99 AS DAM_LEN_M, 1.0 AS AREA_SKM, -99.0 AS CAP_MCM, -99.0 AS POWER_MW, '' AS MAIN_USE,
            ST_Point(40, 0) AS geometry;
        CREATE TABLE t_gdw_res AS SELECT * EXCLUDE (geometry),
            ST_GeomFromText('POLYGON((30.0021 0, 30.0025 0, 30.0025 0.0002, 30.0021 0.0002, 30.0021 0))') AS geometry FROM t_gdw_dams;
    """)


def test_a_pond_a_dam_touches_is_a_reservoir_and_a_river_is_not(con):
    touch_tables(con)
    rows = con.execute(f"SELECT osm_id FROM ({rules.dams_query('t_infra', 't_water', 't_gdw_dams', 't_gdw_res')}) "
                       f"WHERE kind = 'reservoir' AND source = 'osm' ORDER BY 1").fetchall()
    # w2 and w3 touch the dam. w4 is a river, w5 is 1 km off, w6 touches it but meets the Global Dam Watch reservoir.
    # w7 and w8 touch it and are over 10 km²: only w8, named as a reservoir, is one.
    assert rows == [("w2",), ("w3",), ("w8",)]
    untested = con.execute(f"SELECT count(*) FROM ({rules.dams_query('t_infra', 't_water', 't_gdw_dams', 't_gdw_res', touch=False)}) "
                           f"WHERE kind = 'reservoir' AND source = 'osm'").fetchone()[0]
    assert untested == 4  # a seed already holds only touched rows: w5 would be kept, so the seed must drop it


def test_the_seed_keeps_a_pond_touched_by_a_dam_stored_across_the_block_edge(con, tmp_path):
    seed = load("seed")
    con.execute("""
        CREATE TABLE overture AS SELECT * FROM (VALUES
            ('a', 'pond', 'pond', 'POLYGON((9.99 5, 9.99995 5, 9.99995 5.01, 9.99 5))'),
            ('b', 'pond', 'pond', 'POLYGON((9.5 5, 9.51 5, 9.51 5.01, 9.5 5))'),
            ('c', 'river', 'river', 'POLYGON((9.99 4.99, 9.99995 4.99, 9.99995 5, 9.99 4.99))'),
            ('d', 'reservoir', 'reservoir', 'POLYGON((3 3, 3.1 3, 3.1 3.1, 3 3))'),
            ('e', 'water', 'water', 'LINESTRING(9.99 5.005, 10.0001 5.005)')
        ) t(id, subtype, class, wkt)
    """)
    source = """(SELECT id, subtype, class, {'primary': NULL::VARCHAR} AS names,
                 [{'dataset': 'OpenStreetMap', 'record_id': 'w' || id || '@3'}] AS sources, MAP {'a': 'b'} AS source_tags,
                 {'xmin': ST_XMin(g), 'ymin': ST_YMin(g), 'xmax': ST_XMax(g), 'ymax': ST_YMax(g)} AS bbox, g AS geometry
                 FROM (SELECT *, ST_GeomFromText(wkt) AS g FROM overture))"""
    # The dam is stored in the east block, 10°E: the pond's own block reads it as a neighbour.
    con.execute("CREATE TABLE block_dams AS SELECT ST_GeomFromText('LINESTRING(10.00002 4.99, 10.00002 5.01)') AS geometry")
    record = seed.write_block(con, source, (0, 0, 10, 10), tmp_path / "0N_000E.parquet", "block_dams")
    assert record["by_class"] == {"pond/pond": 1, "reservoir/reservoir": 1} and record["touched_rows"] == 1
    kept = con.execute(f"SELECT id FROM read_parquet('{tmp_path}/0N_000E.parquet') ORDER BY 1").fetchall()
    assert kept == [("a",), ("d",)]  # b is not touched, c is a river, e is a line
    assert seed.write_block(con, source, (0, 0, 10, 10), tmp_path / "v1.parquet")["by_class"] == {"reservoir/reservoir": 1}


def card_tables(con, tmp_path):
    """Two Global Dam Watch dams in block 0N_000E, without reservoirs. Dam 1 at 9.998°E has two OpenStreetMap walls,
    the nearer stored in block 0N_010E. Dam 2 has no wall. Dam 3 has a reservoir, stored in another block."""
    def infra(name, rows):
        return write_parquet(con, f"SELECT *, {BBOX} FROM (SELECT * FROM (VALUES {', '.join(rows)}) t(subtype, class, name, osm_id, source_tags, geometry))",
                             tmp_path / f"infra-{name}.parquet")
    west = infra("west", ["('water', 'dam', 'Far wall', 'w2', MAP {'a': 'b'}, ST_GeomFromText('LINESTRING(9.992 5, 9.993 5)'))"])
    east = infra("east", ["('water', 'dam', 'Near wall', 'w1', MAP {'a': 'b'}, ST_GeomFromText('LINESTRING(10.0005 5, 10.001 5)'))"])
    gdw = {"barriers": write_parquet(con, f"""SELECT *, {BBOX} FROM (
               SELECT {GDW_COLS.format(id=1, name='Old name')}, ST_Point(9.998, 5.0) AS geometry UNION ALL
               SELECT {GDW_COLS.format(id=2, name='Lone')}, ST_Point(5, 5) AS geometry UNION ALL
               SELECT {GDW_COLS.format(id=3, name='Big')}, ST_Point(6, 6) AS geometry)""", tmp_path / "barriers.parquet"),
           "reservoirs": write_parquet(con, f"SELECT *, {BBOX} FROM (SELECT {GDW_COLS.format(id=3, name='Big')}, "
                                       f"ST_GeomFromText('POLYGON((6 6, 16 6, 16 7, 6 7, 6 6))') AS geometry)", tmp_path / "reservoirs.parquet")}
    return west, east, gdw


def test_each_gdw_card_is_drawn_once_on_its_reservoir_its_nearest_wall_or_its_point(con, tmp_path):
    west, east, gdw = card_tables(con, tmp_path)
    features = []
    for name, bounds, home, other in (("west", (0.0, 0.0, 10.0, 10.0), west, [east]), ("east", (10.0, 0.0, 20.0, 10.0), east, [west])):
        sources = tiles.block_sources(con, bounds, home, other, None, gdw)
        tiles.write_block_features(con, sources, tmp_path / f"d-{name}.parquet", tmp_path / f"w-{name}.parquet")
        features += list(tiles.features_from(tmp_path / f"d-{name}.parquet", None, con))
    cards = [(f["properties"].get("gdw_id"), f["properties"].get("osm_id"), f["geometry"]["type"], f["properties"]["source"])
             for f in features if f["tippecanoe"]["minzoom"] > tiles.POINT_MAX_ZOOM and f["tippecanoe"]["layer"] == "dams"]
    assert sorted(cards, key=str) == sorted([
        (1, "w1", "LineString", "gdw"),  # the nearer wall, across the edge, carries dam 1's card
        (1, None, "LineString", "osm"),  # the farther wall is only a matched line
        (2, None, "Point", "gdw"),  # dam 2 has no wall: the card is on its point
    ], key=str)  # dam 3's card is on its reservoir, written by the block that stores it
    near = next(f["properties"] for f in features if f["properties"].get("osm_id") == "w1")
    assert (near["name"], near["alt_name"]) == ("Far wall", "Old name")  # the lowest matched OpenStreetMap name
    dots = sorted((f["properties"].get("name", ""), f["tippecanoe"]["minzoom"]) for f in features
                  if f["tippecanoe"]["layer"] == "dams" and f["tippecanoe"]["maxzoom"] == tiles.POINT_MAX_ZOOM)
    assert dots == [("", 2), ("Far wall", 2), ("Lone", 2)]  # dam 3 is a dot with only its source; walls have none


def named_tables(con):
    """An OpenStreetMap dam at 30°E 0°S. Away from it: a pond named as a dam, a waterhole, a 120 km² étang and a
    small one, and a named dam inside a Global Dam Watch reservoir. Touching the dam: an unnamed pond."""
    con.execute("""
        CREATE TABLE n_infra AS SELECT 'water' AS subtype, 'dam' AS class, NULL::VARCHAR AS name, 'w1' AS osm_id,
            MAP {'a': 'b'} AS source_tags, ST_GeomFromText('LINESTRING(30 0, 30.003 0)') AS geometry;
        CREATE TABLE n_water AS SELECT id, subtype, class, name, osm_id, MAP {'a': 'b'} AS source_tags, ST_GeomFromText(wkt) AS geometry
        FROM (VALUES
            ('a', 'water', 'water', 'Makhohlola Dam', 'w2', 'POLYGON((31 0, 31.001 0, 31.001 0.001, 31 0))'),
            ('b', 'water', 'water', 'Zambhala Waterhole', 'w3', 'POLYGON((32 0, 32.001 0, 32.001 0.001, 32 0))'),
            ('c', 'lake', 'lake', 'Étang de Berre', 'w4', 'POLYGON((33 0, 33.1 0, 33.1 0.1, 33 0.1, 33 0))'),
            ('d', 'pond', 'pond', 'Étang Minet', 'w5', 'POLYGON((34 0, 34.001 0, 34.001 0.001, 34 0))'),
            ('e', 'water', 'water', 'Inside Dam', 'w6', 'POLYGON((35 0, 35.001 0, 35.001 0.001, 35 0))'),
            ('f', 'pond', 'pond', NULL, 'w7', 'POLYGON((30 0.00005, 30.001 0.00005, 30.001 0.001, 30 0.00005))'),
            ('g', 'water', 'water', 'Beaver Dam Lake', 'w8', 'POLYGON((36 0, 36.001 0, 36.001 0.001, 36 0))')
        ) t(id, subtype, class, name, osm_id, wkt);
        CREATE TABLE n_gdw_dams AS SELECT 7 AS GDW_ID, '' AS DAM_NAME, '' AS RES_NAME, '' AS RIVER, '' AS COUNTRY, -99 AS YEAR_DAM,
            -99 AS DAM_HGT_M, -99 AS DAM_LEN_M, 1.0 AS AREA_SKM, -99.0 AS CAP_MCM, -99.0 AS POWER_MW, '' AS MAIN_USE,
            ST_Point(35.0005, 0.0002) AS geometry;
        CREATE TABLE n_gdw_res AS SELECT * EXCLUDE (geometry),
            ST_GeomFromText('POLYGON((34.999 -0.001, 35.002 -0.001, 35.002 0.002, 34.999 0.002, 34.999 -0.001))') AS geometry FROM n_gdw_dams;
    """)


def test_water_named_as_a_dam_is_a_reservoir_without_a_wall_and_a_waterhole_is_not(con):
    named_tables(con)
    rows = con.execute(f"SELECT osm_id, name FROM ({rules.dams_query('n_infra', 'n_water', 'n_gdw_dams', 'n_gdw_res')}) "
                       f"WHERE kind = 'reservoir' AND source = 'osm' ORDER BY 1").fetchall()
    # w2 is named a dam, w5 is a small étang, w7 touches the wall. w3 is a waterhole, w4 an étang over 10 km², w6
    # meets the Global Dam Watch reservoir, and w8 is a beaver dam.
    assert [r[0] for r in rows] == ["w2", "w5", "w7"]
    gdw = con.execute(f"SELECT name FROM ({rules.dams_query('n_infra', 'n_water', 'n_gdw_dams', 'n_gdw_res')}) "
                      f"WHERE source = 'gdw' AND kind = 'reservoir'").fetchall()
    assert gdw == [("Inside Dam",)]  # the unnamed Global Dam Watch reservoir borrows the name of the water it meets


def test_names_are_borrowed_between_a_wall_and_its_water(con):
    con.execute("""
        CREATE TABLE b_infra AS SELECT * FROM (VALUES
            ('water', 'dam', NULL, 'w1', ST_GeomFromText('LINESTRING(30 0, 30.003 0)')),
            ('water', 'dam', 'Named Wall', 'w2', ST_GeomFromText('LINESTRING(31 0, 31.003 0)')),
            ('water', 'dam', NULL, 'w3', ST_GeomFromText('LINESTRING(32 0, 32.003 0)'))
        ) t(subtype, class, name, osm_id, geometry);
        CREATE OR REPLACE TABLE b_infra AS SELECT subtype, class, name, osm_id, MAP {'a': 'b'} AS source_tags, geometry FROM b_infra;
        CREATE TABLE b_water AS SELECT id, subtype, class, name, osm_id, MAP {'a': 'b'} AS source_tags, ST_GeomFromText(wkt) AS geometry
        FROM (VALUES
            ('a', 'reservoir', 'reservoir', 'Big Water', 'w4', 'POLYGON((30 0.00005, 30.002 0.00005, 30.002 0.002, 30 0.00005))'),
            ('b', 'reservoir', 'reservoir', 'Small Water', 'w5', 'POLYGON((30 -0.00005, 30.001 -0.00005, 30.001 -0.001, 30 -0.00005))'),
            ('c', 'reservoir', 'reservoir', NULL, 'w6', 'POLYGON((31 0.00005, 31.001 0.00005, 31.001 0.001, 31 0.00005))'),
            ('d', 'reservoir', 'reservoir', 'Behind Three', 'w7', 'POLYGON((32 0.00005, 32.001 0.00005, 32.001 0.001, 32 0.00005))')
        ) t(id, subtype, class, name, osm_id, wkt);
        CREATE TABLE b_gdw_dams AS SELECT 9 AS GDW_ID, '' AS DAM_NAME, '' AS RES_NAME, '' AS RIVER, '' AS COUNTRY, -99 AS YEAR_DAM,
            -99 AS DAM_HGT_M, -99 AS DAM_LEN_M, 1.0 AS AREA_SKM, -99.0 AS CAP_MCM, -99.0 AS POWER_MW, '' AS MAIN_USE,
            ST_Point(32.0015, -0.001) AS geometry;
        CREATE TABLE b_gdw_res AS SELECT * FROM b_gdw_dams WHERE false;
    """)
    rows = dict(((r[0], r[1], r[2]), r[3]) for r in con.execute(
        f"SELECT kind, source, coalesce(osm_id, ''), name FROM ({rules.dams_query('b_infra', 'b_water', 'b_gdw_dams', 'b_gdw_res')})").fetchall())
    assert rows[("dam", "osm", "w1")] == "Big Water"  # the larger of the two named waters it touches
    assert rows[("reservoir", "osm", "w6")] == "Named Wall"  # the unnamed water takes its wall's name
    # Global Dam Watch dam 9 has no name and no reservoir: its card is on wall w3, named from the water behind it.
    assert rows[("dam", "gdw", "w3")] == "Behind Three"


def test_a_natural_lake_a_dam_controls_is_drawn_as_a_lake(con):
    con.execute("""
        CREATE TABLE l_res AS SELECT * FROM (VALUES
            (1, 'Lake Victoria', 'Owen Falls', 'Yes', 'POLYGON((30 0, 31 0, 31 1, 30 1, 30 0))'),
            (2, 'Pedder', 'Serpentine', 'Yes', 'POLYGON((32 0, 33 0, 33 1, 32 1, 32 0))'),
            (3, 'Notigi Reservoir', 'Notigi Control Structure', 'Yes', 'POLYGON((34 0, 35 0, 35 1, 34 1, 34 0))'),
            (4, 'Kariba', 'Kariba', '', 'POLYGON((36 0, 37 0, 37 1, 36 1, 36 0))')
        ) t(GDW_ID, RES_NAME, DAM_NAME, LAKE_CTRL, wkt);
        CREATE OR REPLACE TABLE l_res AS SELECT * EXCLUDE (wkt), '' AS ALT_NAME, ST_GeomFromText(wkt) AS geometry FROM l_res;
        CREATE TABLE l_water AS SELECT 'reservoir' AS subtype, 'reservoir' AS class,
            ST_GeomFromText('POLYGON((32 0, 33 0, 33 0.8, 32 0.8, 32 0))') AS geometry;
    """)
    lakes = con.execute(f"SELECT GDW_ID FROM ({rules.natural_lakes_query('l_res', 'l_water')})").fetchall()
    # Pedder is mostly tagged as a reservoir, Notigi is named one, and Kariba's dam does not control a lake.
    assert lakes == [(1,)]
    con.execute("""
        CREATE TABLE l_dams AS SELECT GDW_ID, DAM_NAME, RES_NAME, '' AS RIVER, '' AS COUNTRY, -99 AS YEAR_DAM, -99 AS DAM_HGT_M,
            -99 AS DAM_LEN_M, 1.0 AS AREA_SKM, -99.0 AS CAP_MCM, -99.0 AS POWER_MW, '' AS MAIN_USE, ST_Centroid(geometry) AS geometry
        FROM l_res WHERE GDW_ID = 1;
        CREATE TABLE l_gres AS SELECT GDW_ID, DAM_NAME, RES_NAME, '' AS RIVER, '' AS COUNTRY, -99 AS YEAR_DAM, -99 AS DAM_HGT_M,
            -99 AS DAM_LEN_M, 1.0 AS AREA_SKM, -99.0 AS CAP_MCM, -99.0 AS POWER_MW, '' AS MAIN_USE, geometry FROM l_res WHERE GDW_ID = 1;
        CREATE TABLE l_infra AS SELECT 'water' AS subtype, 'dam' AS class, NULL::VARCHAR AS name, 'w1' AS osm_id,
            MAP {'a': 'b'} AS source_tags, ST_GeomFromText('LINESTRING(40 0, 40.1 0)') AS geometry WHERE false;
        CREATE TABLE l_osm AS SELECT 'x' AS id, 'water' AS subtype, 'water' AS class, 'Victoria part' AS name, 'w9' AS osm_id,
            MAP {'a': 'b'} AS source_tags, ST_GeomFromText('POLYGON((30.1 0.1, 30.2 0.1, 30.2 0.2, 30.1 0.1))') AS geometry;
    """)
    out = con.execute(f"SELECT kind, source, shown FROM ({rules.dams_query('l_infra', 'l_osm', 'l_dams', 'l_gres', natural_lakes='(SELECT 1 AS GDW_ID)', touch=False)}) "
                      "ORDER BY ALL").fetchall()
    # No Global Dam Watch reservoir is written; Owen Falls keeps its card on its point; the OpenStreetMap water that
    # meets the lake is still dropped.
    assert out == [("dam", "gdw", "point")]


def test_the_seed_keeps_water_named_as_a_dam_that_no_dam_touches(con, tmp_path):
    seed = load("seed")
    con.execute("""
        CREATE TABLE overture AS SELECT * FROM (VALUES
            ('a', 'water', 'water', 'Makhohlola Dam', 'POLYGON((5 5, 5.001 5, 5.001 5.001, 5 5))'),
            ('b', 'water', 'water', 'Zambhala Waterhole', 'POLYGON((6 5, 6.001 5, 6.001 5.001, 6 5))'),
            ('c', 'pond', 'pond', 'Nový rybník', 'POLYGON((7 5, 7.001 5, 7.001 5.001, 7 5))')
        ) t(id, subtype, class, name, wkt)
    """)
    source = """(SELECT id, subtype, class, {'primary': name} AS names,
                 [{'dataset': 'OpenStreetMap', 'record_id': 'w' || id || '@3'}] AS sources, MAP {'a': 'b'} AS source_tags,
                 {'xmin': ST_XMin(g), 'ymin': ST_YMin(g), 'xmax': ST_XMax(g), 'ymax': ST_YMax(g)} AS bbox, g AS geometry
                 FROM (SELECT *, ST_GeomFromText(wkt) AS g FROM overture))"""
    con.execute("CREATE TABLE block_dams AS SELECT ST_GeomFromText('LINESTRING(1 1, 1.01 1)') AS geometry")
    record = seed.write_block(con, source, (0, 0, 10, 10), tmp_path / "0N_000E.parquet", "block_dams")
    kept = con.execute(f"SELECT id FROM read_parquet('{tmp_path}/0N_000E.parquet') ORDER BY 1").fetchall()
    assert kept == [("a",), ("c",)] and record["named_rows"] == 2
