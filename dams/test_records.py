"""Task 02: the block records, the merge and the v5 tile features on fixtures, without network.

Run: python -m pytest dams   (in its own session: energy/, water/ and mines/ each have a rules.py)
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

import edits  # noqa: E402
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


def edit(dam_id: str, field: str, value: str, source_url: str = "") -> dict:
    return {"dam_id": dam_id, "field": field, "value": value, "source_url": source_url}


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


def dam(area=None, **values) -> dict:
    return {"area_km2": area} | values


def reg(name, capacity=None, height=None, names=()) -> dict:
    return {"name": name, "names": list(names), "capacity_mcm": capacity, "height_m": height}


def pair(key, dam_id, km=0.0, anchor_km=None) -> dict:
    return {"source": "register_us", "key": key, "dam_id": dam_id, "tier": "near", "km": km, "anchor_km": anchor_km, "part_of": None}


def chosen(candidates, values, dams, names, gdw=None) -> dict[str, str]:
    norms = {k: {merge.match.norm(n) for n in v} for k, v in names.items()}
    out, _ = merge.choose_registers(candidates, values, dams, norms, gdw or {})
    return {d: m["key"] for d, m in out.items()}


def test_a_pond_on_the_shore_does_not_beat_the_dam():  # Garrison Dam
    gdw = {"gdw:20": {"CAP_MCM": 30220.0, "DAM_HGT_M": 64.0}}
    values = {"POND": reg("De Trobriand GMA 5", 0.31, 3.66), "ND1": reg("Garrison Dam", 29382.0, 64.0)}
    pairs = [pair("POND", "gdw:20", 0.0), pair("ND1", "gdw:20", 0.4, 0.4)]
    names = {"gdw:20": {"Garrison Dam", "Lake Sakakawea"}}
    assert chosen(pairs, values, {"gdw:20": dam(1130.3)}, names, gdw) == {"gdw:20": "ND1"}
    assert chosen(pairs[:1], values, {"gdw:20": dam(1130.3)}, names, gdw) == {}  # nothing rather than the pond


def test_a_pond_and_its_wall_share_a_register_dam_by_name():
    values = {"S7": reg("SCS-Quapaw Creek Site-07", 1.0)}
    pairs = [pair("S7", "osm:w1", 0.015), pair("S7", "osm:n2", 0.04, 0.04), pair("S7", "osm:n3", 0.5, 0.5)]
    names = {"osm:w1": {"Quapaw Creek Site 7 Reservoir"}, "osm:n2": {"Quapaw Creek Site 7 Dam"}, "osm:n3": {"Quapaw Creek Site 8 Dam"}}
    dams = {k: dam(0.2) for k in names}
    assert chosen(pairs, values, dams, names) == {"osm:w1": "S7", "osm:n2": "S7"}
    assert not merge.match.names_match("quapaw creek site 7", "quapaw creek site 8")


def test_a_side_wall_does_not_stand_for_the_dam():  # Mossyrock
    gdw = {"gdw:548": {"CAP_MCM": 2078.4, "DAM_HGT_M": 185.0}}
    values = {"DIKE": reg("Mossyrock Dike", 2078.0, 7.0), "MAIN": reg("Mossyrock", 2078.0, 184.7)}
    pairs = [pair("DIKE", "gdw:548", 0.0, 0.0), pair("MAIN", "gdw:548", 0.3, 0.3)]
    assert chosen(pairs, values, {"gdw:548": dam(48.0)}, {"gdw:548": {"Mossyrock"}}, gdw) == {"gdw:548": "MAIN"}
    assert chosen(pairs[:1], values, {"gdw:548": dam(48.0)}, {"gdw:548": {"Mossyrock"}}, gdw) == {}
    assert chosen(pairs, values, {"gdw:548": dam(48.0)}, {"gdw:548": {"Mossyrock"}}) == {"gdw:548": "MAIN"}


def test_a_dam_is_not_given_to_the_reservoir_below_it():  # Grand Coulee and Rufus Woods Lake
    gdw = {"gdw:105": {"CAP_MCM": 6395.6, "DAM_HGT_M": 168.0}}
    values = {"WA262": reg("Grand Coulee Dam", 11984.0, 167.6), "WA299": reg("Chief Joseph Dam", 731.0, 70.1)}
    pairs = [pair("WA262", "osm:r1", 0.0), pair("WA262", "gdw:105", 0.3, 0.3), pair("WA299", "osm:r1", 0.1, 0.1)]
    names = {"osm:r1": {"Rufus Woods Lake", "Chief Joseph Dam"}, "gdw:105": {"Grand Coulee"}}
    assert chosen(pairs, values, {"osm:r1": dam(34.3), "gdw:105": dam(320.0)}, names, gdw) == \
        {"gdw:105": "WA262", "osm:r1": "WA299"}


def test_a_register_dam_without_a_shared_name_needs_a_wall_or_a_size():
    values = {"A": reg("Smith Pond", 0.1)}
    assert chosen([pair("A", "osm:w1", 0.2)], values, {"osm:w1": dam(0.05)}, {"osm:w1": {"Jones Lake"}}) == {}
    assert chosen([pair("A", "osm:w1", 0.2, 0.2)], values, {"osm:w1": dam(0.05)}, {"osm:w1": {"Jones Lake"}}) == {"osm:w1": "A"}
    assert chosen([pair("A", "osm:w1", 0.2)], values, {"osm:w1": dam(0.05)}, {"osm:w1": set()}) == {"osm:w1": "A"}


def item(dam_id, km, tier="name", part_of=None) -> dict:
    return {"source": "wikidata", "key": "Q1", "dam_id": dam_id, "tier": tier, "km": km, "anchor_km": None, "part_of": part_of}


def test_a_wikidata_item_belongs_to_one_dam_and_the_parts_that_touch_it():
    dams = {"gdw:7": dam(5.0), "osm:w1": dam(0.1), "osm:w2": dam(0.1)}
    kept = merge.choose_items([item("gdw:7", 0.0), item("osm:w1", 0.0, part_of="gdw:7"), item("osm:w2", 3.0)], dams)
    assert {k: m["part"] for k, m in kept.items()} == {"gdw:7": False, "osm:w1": True}


def test_south_africa_takes_the_main_wall_of_several_rows():  # Voëlvlei
    register = [{"no": 0, "name": "Voelvlei Dam", "river": "Vogelvlei", "capacity_mcm": 0.168},
                {"no": 1, "name": "Voelvlei Dam", "river": "Vogelvlei", "capacity_mcm": 164.0}]
    targets = [{"dam_id": "gdw:1", "names": {"voelvlei"}}]
    found, ambiguous, _ = merge.match.za_by_name(register, targets, {"gdw:1": "vogelvlei"}, {"gdw:1": 168.2})
    assert (found, ambiguous) == ([(1, "gdw:1", "name+river")], 1)


def test_text_names_and_links_are_cleaned():
    assert merge.tidy("DOI BLM") == "DOI BLM"
    assert merge.tidy("US FISH AND WILDLIFE SERVICE") == "US Fish and Wildlife Service"
    assert merge.tidy("O'BRIEN COULEE DAM") == "O'Brien Coulee Dam"
    assert merge.tidy("Unknown") is None
    assert merge.proper_name("DAM") is None and merge.proper_name("Dam 5") == "Dam 5"
    assert merge.web_link("https://nid.sec.usace.army.mil/#/dams/system//summary") is None
    assert merge.web_link("https://x.org/WY1 /summary") is None and merge.web_link("see report") is None


def merged(con, tmp_path, block_rows, matches, edited=None, **sources):
    block = tmp_path / "blocks" / "b1"
    block.mkdir(parents=True)
    records.write_rows(con, block / "dams.parquet", block_rows, records.DAM_TYPES)
    records.write_rows(con, block / "matches.parquet", matches, records.MATCH_TYPES)
    out = tmp_path / "merged"
    summary = merge.merge([block], out, write_sources(con, tmp_path / "sources", **sources),
                          write_gdw(con, tmp_path / "gdw.parquet"), edited)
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


def test_heights_in_feet_and_edits(con, tmp_path):  # Oroville and Mobayi-Mbongo
    edited = tmp_path / edits.NAME
    edits.write(edited, [edit("osm:w1", "since", "1989", "https://example.org/x"), edit("osm:w1", "barrier", "partial")])
    _, rows, index = merged(con, tmp_path, [block_row("osm:w1", osm_name="Oroville Dam", names=["Oroville Dam"])],
                            [{"source": "wikidata", "key": "Q1", "dam_id": "osm:w1", "tier": "name", "km": 0.1}], edited,
                            wikidata=[source_row(key="Q1", lon=30.0, lat=-25.0, year=1968, name="Oroville Dam", height_m=770.0)])
    row = rows["osm:w1"]
    assert (row["since"], row["year_source"], row["year_url"], row["barrier"], row["height_m"]) == \
        (1989, "nature-watch-checked", "https://example.org/x", "partial", None)
    assert (index["osm:w1"]["since"], index["osm:w1"]["barrier"]) == (1989, "partial")


def test_an_edited_dam_gets_a_row_and_keeps_its_other_values(con, tmp_path):
    edited = tmp_path / edits.NAME
    edits.write(edited, [edit("osm:w5", "barrier", "partial"), edit("gdw:7", "since", "1999", "https://example.org/y"),
                         edit("osm:w404", "since", "1990", "https://example.org/z")])
    summary, rows, index = merged(con, tmp_path, [block_row("osm:w5", lon=30.5), block_row("osm:w6", lon=30.6),
                                                  block_row("gdw:7", placed="gdw_point", walls=0, gdw_type="Dam")], [], edited)
    assert set(rows) == {"osm:w5", "gdw:7"}  # osm:w6 has no name, year or edit
    assert (rows["osm:w5"]["barrier"], rows["osm:w5"]["since"], index["osm:w5"]["named"]) == ("partial", None, True)
    assert (rows["gdw:7"]["since"], rows["gdw:7"]["before_year"], rows["gdw:7"]["height_m"]) == (1999, None, 40.0)
    assert (summary["edits"], summary["edits_without_a_dam"]) == (3, ["osm:w404"])


def test_a_load_stops_when_the_edits_and_the_file_differ(tmp_path):
    year, wall = edit("gdw:7", "since", "1999", "https://example.org/y"), edit("osm:w5", "barrier", "partial")
    edits.write(tmp_path / edits.NAME, [year, wall])
    kept = edits.read(tmp_path / edits.NAME)
    dams = {"gdw:7": {"since": 1999, "barrier": "full"}, "osm:w5": {"since": None, "barrier": "partial"}}
    assert edits.problems([year, wall], kept, dams) == []
    assert edits.problems([year, wall], [year], dams) == ["osm:w5 barrier partial: approved after the merge"]
    assert edits.problems([year], kept, dams) == ["osm:w5 barrier partial: no longer approved"]
    assert edits.problems([year, wall], kept, dams | {"gdw:7": {"since": 1985, "barrier": "full"}}) == \
        ["gdw:7 since 1999: the file has 1985"]
    assert edits.problems([wall], [wall], {}) == ["osm:w5 barrier partial: the records have no such dam"]
    edits.write(tmp_path / "bad.csv", [edit("gdw:7", "name", "X")])
    with pytest.raises(SystemExit):
        edits.read(tmp_path / "bad.csv")


def test_south_africa_takes_the_openstreetmap_name_first(con, tmp_path):  # Gariep Dam
    for place, lon, name in (("ZAF", 30.0, "Gariep Dam"), (None, 50.0, "Zqx Dam")):
        folder = tmp_path / str(place)
        folder.mkdir()
        _, rows, _ = merged(con, folder, [block_row("gdw:7", lon=lon, osm_name="Gariep Dam", names=["Gariep Dam"],
                                                    gdw_type="Dam")], [])
        assert (rows["gdw:7"]["iso3"], rows["gdw:7"]["name"]) == (place, name)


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


def test_a_load_is_refused_when_values_belong_to_other_dams(con, tmp_path):
    import load

    for name, capacity, failed in (("good", 100.0, 0), ("bad", 0.1, 1)):
        con.execute(f"""COPY (SELECT 'gdw:' || i AS dam_id, 'X' AS name, 'usace-nid' AS year_source, 1950 AS since,
            30.0 AS height_m, CASE WHEN i < 5 THEN {capacity} ELSE 100.0 END AS capacity_mcm FROM range(100) t(i))
            TO '{tmp_path / name}.parquet' (FORMAT parquet)""")
        con.execute(f"""COPY (SELECT i AS GDW_ID, 1950 AS YEAR_DAM, 30.0 AS DAM_HGT_M, 100.0 AS CAP_MCM FROM range(100) t(i))
            TO '{tmp_path / 'g'}.parquet' (FORMAT parquet)""")
        assert len(load.disagreement(tmp_path / f"{name}.parquet", tmp_path / "g.parquet")["failed"]) == failed
