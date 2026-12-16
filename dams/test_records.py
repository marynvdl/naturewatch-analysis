"""Task 02: the block records, the merge and the v5 tile features on fixtures, without network.

Run: python -m pytest dams   (in its own session: energy/, water/ and mines/ each have a rules.py)
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

import merge  # noqa: E402
import model  # noqa: E402
import records  # noqa: E402
import tiles  # noqa: E402

SOURCE_TYPES = {
    "key": "VARCHAR", "lon": "DOUBLE", "lat": "DOUBLE", "year": "INTEGER", "year_from": "VARCHAR", "name": "VARCHAR",
    "names": "VARCHAR[]", "river": "VARCHAR", "owner": "VARCHAR", "operator": "VARCHAR", "purpose": "VARCHAR",
    "height_m": "DOUBLE", "capacity_mcm": "DOUBLE", "article": "VARCHAR", "url": "VARCHAR",
}
POND = "POLYGON((30.00 -25.00, 30.01 -25.00, 30.01 -24.99, 30.00 -24.99, 30.00 -25.00))"
DRY = "POLYGON((30.10 -25.00, 30.11 -25.00, 30.11 -24.99, 30.10 -24.99, 30.10 -25.00))"
FARM = "POLYGON((30.20 -25.00, 30.21 -25.00, 30.21 -24.99, 30.20 -24.99, 30.20 -25.00))"
WALL = "LINESTRING(30.20 -25.0001, 30.21 -25.0001)"
GDW_POINT = "POINT(30.50 -25.00)"


@pytest.fixture()
def con():
    return model.connect()


def source_row(**values) -> dict:
    return {k: values.get(k) for k in SOURCE_TYPES} | {"names": values.get("names", [])}


def write_sources(con, folder: Path, **rows) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("wikidata", "register_us", "register_no", "register_za"):
        records.write_rows(con, folder / f"{name}.parquet", rows.get(name, []), SOURCE_TYPES)
    con.execute(f"COPY (SELECT 'ZAF' AS iso3, 'South Africa' AS country, "
                f"ST_GeomFromText('POLYGON((29 -26, 31 -26, 31 -24, 29 -24, 29 -26))') AS geometry) "
                f"TO '{folder / 'countries.parquet'}' (FORMAT parquet)")
    return folder


def write_gdw(con, path: Path) -> Path:
    con.execute(f"""COPY (SELECT * FROM (VALUES
            (7, 'Zqx Dam', NULL, NULL, 'Zqx River', -99, 1985, 40.0, 12.5, -99.0, 'Irrigation', NULL, 'Dam', 'Instream'),
            (8, NULL, NULL, NULL, NULL, 1990, -99, -99.0, -99.0, -99.0, NULL, NULL, 'Low Permeable Dam', 'Instream')
        ) t(GDW_ID, DAM_NAME, RES_NAME, ALT_NAME, RIVER, YEAR_DAM, PRE_YEAR, DAM_HGT_M, CAP_MCM, POWER_MW, MAIN_USE, URL,
            DAM_TYPE, INSTREAM)) TO '{path}' (FORMAT parquet)""")
    return path


def write_features(con, path: Path) -> Path:
    """Home dam rows of one block, as water/tiles.py writes them: a pond on a stream, a dry pond, a farm dam with its
    wall and a start_date, and a Global Dam Watch point."""
    con.execute(f"""COPY (SELECT kind, source, gdw_id, name, NULL::VARCHAR AS alt_name, NULL::VARCHAR AS reservoir,
                                 NULL::VARCHAR AS river, NULL::VARCHAR AS country, NULL::INTEGER AS year,
                                 NULL::DOUBLE AS height_m, NULL::DOUBLE AS length_m, NULL::DOUBLE AS area_km2,
                                 NULL::DOUBLE AS capacity_mcm, NULL::DOUBLE AS power_mw, NULL::VARCHAR AS main_use,
                                 operator, start_date, osm_id, shown, ST_GeomFromText(wkt) AS geometry
                          FROM (VALUES
            ('reservoir', 'osm', NULL, NULL, NULL, NULL, 'w1', NULL, '{POND}'),
            ('reservoir', 'osm', NULL, NULL, NULL, NULL, 'w2', NULL, '{DRY}'),
            ('reservoir', 'osm', NULL, 'Boskop', NULL, NULL, 'w3', NULL, '{FARM}'),
            ('dam', 'osm', NULL, 'Boskop Dam', 'Zqx Water Board', '1959-04', 'w4', 'own', '{WALL}'),
            ('dam', 'gdw', 7, 'Zqx Dam', NULL, NULL, NULL, 'point', '{GDW_POINT}')
        ) t(kind, source, gdw_id, name, operator, start_date, osm_id, shown, wkt)) TO '{path}' (FORMAT parquet)""")
    return path


def test_block_records_ids_points_barrier_and_matches(con, tmp_path):
    features = write_features(con, tmp_path / "features.parquet")
    gdw = write_gdw(con, tmp_path / "gdw.parquet")
    sources = write_sources(con, tmp_path / "sources", register_us=[
        source_row(key="US1", lon=30.205, lat=-25.0002, year=2018, name="BOSKOP DAM"),  # at the wall
        source_row(key="US2", lon=31.5, lat=-25.0, year=2000),  # nowhere near a dam
    ], wikidata=[source_row(key="Q1", lon=30.205, lat=-24.995, year=1959, name="Boskop Dam")])
    streams = tmp_path / "streams.parquet"
    con.execute(f"""COPY (SELECT 'stream' AS subtype, {{'xmin': 30.005, 'ymin': -25.01, 'xmax': 30.005, 'ymax': -24.98}} AS bbox,
                                 ST_GeomFromText('LINESTRING(30.005 -25.01, 30.005 -24.98)') AS geometry)
                    TO '{streams}' (FORMAT parquet)""")
    out = tmp_path / "block"
    record = records.block_records(con, features, str(gdw), [], sources, (30, -30, 40, -20), out,
                                   f"read_parquet('{streams}')")
    dams = {r[0]: r[1:] for r in con.execute(
        f"SELECT dam_id, barrier, crosses, osm_year, osm_name, placed FROM read_parquet('{out / 'dams.parquet'}')").fetchall()}
    assert dams["osm:w1"][:2] == ("full", True)  # a stream runs through the pond
    assert dams["osm:w2"][:2] == ("unknown", False)
    assert dams["osm:w3"] == ("full", None, 1959, "Boskop Dam", "reservoir")  # its wall shares the reservoir's id
    assert dams["gdw:7"][0] == "full" and dams["gdw:7"][3] is None  # no OpenStreetMap name
    assert record["streams_read"] == 1 and record["crossing"] == 1
    matched = {(s, k): d for s, k, d in con.execute(
        f"SELECT source, key, dam_id FROM read_parquet('{out / 'matches.parquet'}')").fetchall()}
    assert matched == {("register_us", "US1"): "osm:w3", ("wikidata", "Q1"): "osm:w3"}


def test_block_records_without_streams_leaves_wall_less_ponds_unknown(con, tmp_path):
    features = write_features(con, tmp_path / "features.parquet")
    out = tmp_path / "block"
    records.block_records(con, features, str(write_gdw(con, tmp_path / "gdw.parquet")), [],
                          write_sources(con, tmp_path / "sources"), (30, -30, 40, -20), out, None)
    barrier = dict(con.execute(f"SELECT dam_id, barrier FROM read_parquet('{out / 'dams.parquet'}')").fetchall())
    assert barrier["osm:w1"] == barrier["osm:w2"] == "unknown"


def block_row(dam_id, **values) -> dict:
    row = {"dam_id": dam_id, "lon": 30.0, "lat": -25.0, "placed": "wall", "size": 100.0, "area_km2": None,
           "reservoirs": 0, "walls": 1, "gdw_point": False, "barrier": "full", "gdw_type": None, "gdw_instream": None,
           "crosses": None, "osm_name": None, "osm_operator": None, "osm_year": None, "osm_year_id": None, "names": []}
    return row | values


def test_a_dam_in_two_blocks_is_one_with_the_better_point():
    dams = merge.merge_blocks([
        block_row("osm:w9", lon=10.0, placed="wall", walls=1, osm_year=1970, osm_year_id="w5", names=["A"]),
        block_row("osm:w9", lon=10.1, placed="reservoir", size=0.5, area_km2=0.5, reservoirs=1, walls=0,
                  barrier="unknown", crosses=False, osm_year=1965, osm_year_id="w9", names=["B"]),
        block_row("osm:w8", walls=0, reservoirs=1, placed="reservoir", barrier="unknown", crosses=False),
    ])
    d = dams["osm:w9"]
    assert (d["lon"], d["placed"], d["walls"], d["reservoirs"], d["area_km2"]) == (10.1, "reservoir", 1, 1, 0.5)
    assert d["barrier"] == "full"  # the wall in the other block
    assert (d["osm_year"], d["osm_year_id"], d["names"], d["blocks"]) == (1965, "w9", {"A", "B"}, 2)
    assert dams["osm:w8"]["barrier"] == "unknown"


def test_matches_by_position_go_to_the_nearest_and_a_dam_keeps_its_best():
    kept = merge.resolve_matches([
        {"source": "register_us", "key": "US1", "dam_id": "osm:w1", "tier": "near", "km": 0.8},
        {"source": "register_us", "key": "US1", "dam_id": "osm:w2", "tier": "near", "km": 0.1},  # same row, next block
        {"source": "register_us", "key": "US2", "dam_id": "osm:w2", "tier": "near", "km": 0.4},
        {"source": "wikidata", "key": "Q1", "dam_id": "gdw:7", "tier": "near", "km": 0.2},
        {"source": "wikidata", "key": "Q2", "dam_id": "gdw:7", "tier": "name", "km": 3.0},
    ])
    assert {d: m["key"] for d, m in kept["register_us"].items()} == {"osm:w2": "US1"}
    assert kept["wikidata"]["gdw:7"]["key"] == "Q2"


def merged(con, tmp_path, block_rows, matches, **sources):
    block = tmp_path / "blocks" / "b1"
    block.mkdir(parents=True)
    records.write_rows(con, block / "dams.parquet", block_rows, records.DAM_TYPES)
    records.write_rows(con, block / "matches.parquet", matches, records.MATCH_TYPES)
    out = tmp_path / "merged"
    summary = merge.merge([block], out, write_sources(con, tmp_path / "sources", **sources),
                          write_gdw(con, tmp_path / "gdw.parquet"))
    rows = {r["dam_id"]: r for r in merge.read_rows(con, f"SELECT * FROM read_parquet('{out / 'dams.parquet'}')")}
    index = {r["dam_id"]: r for r in merge.read_rows(con, f"SELECT * FROM read_parquet('{out / 'index.parquet'}')")}
    return summary, rows, index


def test_year_order_before_year_card_values_and_rows(con, tmp_path):
    summary, rows, index = merged(con, tmp_path, [
        block_row("gdw:7", placed="gdw_point", walls=0, gdw_type="Dam"),
        block_row("gdw:8", lon=50.0, placed="gdw_point", walls=0, barrier="partial", gdw_type="Low Permeable Dam"),
        block_row("osm:w3", osm_name="Boskop Dam", osm_operator="Zqx Water Board", osm_year=1959, osm_year_id="w4",
                  names=["Boskop Dam", "Boskop"]),
        block_row("osm:w5", lon=30.5),  # no name, no year: no row
        block_row("osm:w6", lon=30.6, osm_year=2031, osm_year_id="w6"),  # a planned year is no year
    ], [{"source": "register_us", "key": "US1", "dam_id": "osm:w3", "tier": "near", "km": 0.1},
        {"source": "wikidata", "key": "Q1", "dam_id": "osm:w3", "tier": "name", "km": 0.5}],
        register_us=[source_row(key="US1", lon=30.0, lat=-25.0, year=2018, name="BOSKOP DAM", owner="ZQX FARMS",
                                height_m=12.0, url="https://nid.example/US1")],
        wikidata=[source_row(key="Q1", lon=30.0, lat=-25.0, year=1959, name="Boskop Dam",
                             article="https://en.wikipedia.org/wiki/Boskop_Dam", url="https://www.wikidata.org/wiki/Q1")],
        register_za=[source_row(key="Z1", name="ZQX DAM", year=1937, river="Zqx River", capacity_mcm=10.3)])
    assert set(rows) == {"gdw:7", "gdw:8", "osm:w3"}
    boskop = rows["osm:w3"]
    assert (boskop["since"], boskop["year_source"], boskop["year_url"]) == (2018, "usace-nid", "https://nid.example/US1")
    assert (boskop["name"], boskop["owner"], boskop["operator"], boskop["height_m"]) == \
        ("Boskop Dam", "Zqx Farms", "Zqx Water Board", 12.0)
    assert boskop["wikipedia"] == "https://en.wikipedia.org/wiki/Boskop_Dam" and boskop["iso3"] == "ZAF"
    assert boskop["other_names"] == ["Boskop"]
    zqx = rows["gdw:7"]  # South Africa's register by name beats Global Dam Watch's PRE_YEAR
    assert (zqx["since"], zqx["before_year"], zqx["year_source"], zqx["river"], zqx["capacity_mcm"]) == \
        (1937, None, "dws-registered-dams", "Zqx River", 10.3)
    gdw8 = rows["gdw:8"]
    assert (gdw8["since"], gdw8["year_source"], gdw8["barrier"], gdw8["iso3"]) == (1990, "global-dam-watch", "partial", None)
    assert index["osm:w5"]["named"] is False and index["osm:w6"]["since"] is None
    assert summary["since_by_source"]["usace-nid"] == 1 and summary["matched"]["register_za"] == 1


def test_before_year_when_no_source_gives_the_year(con, tmp_path):
    _, rows, _ = merged(con, tmp_path, [block_row("gdw:7", placed="gdw_point", walls=0, gdw_type="Dam")], [])
    assert (rows["gdw:7"]["since"], rows["gdw:7"]["before_year"], rows["gdw:7"]["year_source"]) == \
        (None, 1985, "global-dam-watch")
    assert (rows["gdw:7"]["height_m"], rows["gdw:7"]["power_mw"]) == (40.0, None)  # -99 is no value


def test_tile_features_are_slim(con, tmp_path):
    con.execute("""CREATE TEMP TABLE idx AS SELECT * FROM (VALUES
        ('gdw:7', 30.0, -25.0, 11, 0.02, 1937, 'full', true),
        ('osm:w3', 30.2, -25.0, 9, NULL, NULL, 'unknown', false)
    ) t(dam_id, lon, lat, point_max_zoom, area_km2, since, barrier, named)""")
    points = {f["properties"]["dam_id"]: f for f in tiles.point_features(con, "idx")}
    assert points["gdw:7"]["properties"] == {"dam_id": "gdw:7", "barrier": "full", "named": True, "since": 1937,
                                             "area_km2": 0.02}
    assert points["gdw:7"]["tippecanoe"] == {"layer": "dams", "minzoom": tiles.MIN_ZOOM, "maxzoom": 11}
    assert points["osm:w3"]["tippecanoe"]["minzoom"] == tiles.OSM_DOT_MIN_ZOOM
    assert "since" not in points["osm:w3"]["properties"]
    shapes = tmp_path / "shapes.parquet"
    con.execute(f"""COPY (SELECT dam_id, role, source, ST_GeomFromText(wkt) AS geometry FROM (VALUES
        ('gdw:7', 'reservoir', 'osm', '{POND}'), ('osm:w3', 'wall', 'osm', '{WALL}'), ('gdw:7', 'point', 'gdw', '{GDW_POINT}')
    ) t(dam_id, role, source, wkt)) TO '{shapes}' (FORMAT parquet)""")
    by_layer = {f["tippecanoe"]["layer"]: f for f in tiles.shape_features(con, shapes, "idx")}
    assert set(by_layer) == {"reservoirs", "dams"}  # the Global Dam Watch point is the dam's point instead
    assert set(by_layer["reservoirs"]["properties"]) == {"dam_id", "barrier", "named", "since", "area_km2"}
    assert by_layer["dams"]["properties"] == {"dam_id": "osm:w3", "barrier": "unknown", "named": False,
                                              "kind": "dam", "source": "osm"}
    assert by_layer["dams"]["tippecanoe"]["minzoom"] == tiles.WALL_MIN_ZOOM


def test_a_weir_is_a_partial_barrier(con, tmp_path):
    works = tmp_path / "works.parquet"
    columns = [c for c in tiles._water("rules").WORK_COLUMNS if c != "kind"]
    nulls = ", ".join(f"NULL::VARCHAR AS {c}" for c in columns)
    con.execute(f"""COPY (SELECT kind, {nulls}, ST_GeomFromText(wkt) AS geometry FROM (VALUES
        ('weir', 'LINESTRING(30 -25, 30.001 -25)'), ('canal', 'LINESTRING(30 -25.1, 30.1 -25.1)')
    ) t(kind, wkt)) TO '{works}' (FORMAT parquet)""")
    features = list(tiles.work_features(con, works))
    weirs = [f["properties"] for f in features if f["properties"]["kind"] == "weir"]
    canals = [f["properties"] for f in features if f["properties"]["kind"] == "canal"]
    assert len(weirs) == 2 and all(w["barrier"] == "partial" for w in weirs)  # kind only, then the card
    assert all("barrier" not in c for c in canals)


def test_year_from_date():
    assert records.year_from_date("1967-05") == 1967
    assert records.year_from_date("~1960") == 1960
    assert records.year_from_date("C20") is None
