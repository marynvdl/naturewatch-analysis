"""Energy rules, burn and tile settings on fixtures, without network.

Run: python -m pytest energy
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "roads"))
sys.path.append(str(HERE))

import rules  # noqa: E402

import importlib.util  # noqa: E402


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"energy_{name}", HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sprout = load("sprout")
tiles = load("tiles")


@pytest.mark.parametrize(
    "tag, volts",
    [("400000", 400_000), ("225000;63000", 225_000), ("20000, 400", 20_000), ("", None), (None, None), ("high", None)],
)
def test_volts_takes_the_highest_number(tag, volts):
    assert rules.volts(tag) == volts


@pytest.mark.parametrize(
    "cls, tags, expected",
    [
        ("power_line", {"voltage": "765000"}, 4),
        ("power_line", {"voltage": "400000"}, 4),
        ("power_line", {"voltage": "225000;63000"}, 3),
        ("power_line", {"voltage": "132000"}, 2),
        ("minor_line", {"voltage": "33000"}, 1),
        ("power_line", {}, 2),
        ("minor_line", {}, 1),
        ("power_line", {"voltage": "400000", "location": "underground"}, None),
        ("cable", {"voltage": "63000"}, None),
        ("cable", {"voltage": "63000", "location": "overhead"}, 2),
        ("power_tower", {}, None),
    ],
)
def test_line_class(cls, tags, expected):
    assert rules.line_class(cls, tags) == expected


@pytest.mark.parametrize(
    "source, expected",
    [("solar", "solar"), ("biomass;gas", "fossil"), ("waste;gas", "fossil"), ("coal;biomass", "coal"),
     ("geothermal", "other"), (None, "other"), ("battery", "storage"), ("lignite", "coal")],
)
def test_group_takes_the_dirtiest_source(source, expected):
    assert rules.group(source) == expected


@pytest.mark.parametrize(
    "cls, tags, area, expected",
    [
        ("plant", {"plant:source": "solar"}, 6_000_000, "solar"),
        ("plant", {"plant:source": "oil"}, 0, "fossil"),
        ("generator", {"generator:source": "solar"}, 5_000, "solar"),
        ("generator", {"generator:source": "solar"}, 500, None),
        ("generator", {"generator:source": "solar"}, 0, None),
        ("generator", {"generator:source": "solar", "generator:location": "roof"}, 50_000, None),
        ("generator", {"generator:source": "wind"}, 0, "wind"),
        ("substation", {}, 5_000, "substation"),
        ("substation", {}, 40, None),
        ("substation", {}, 0, None),
        ("power_tower", {}, 0, None),
    ],
)
def test_site_group(cls, tags, area, expected):
    assert rules.site_group(cls, tags, area) == expected


def test_the_burn_values_put_dirtier_groups_higher():
    order = [rules.SITE_VALUES[g] for g in rules.GROUPS]
    assert order == sorted(order, reverse=True)
    assert rules.SITE_VALUES["substation"] < rules.SITE_VALUES["solar"]


@pytest.fixture()
def con():
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    return con


LINES = [
    ("power_line", {"voltage": "765000"}), ("power_line", {"voltage": "225000;63000"}), ("power_line", {}),
    ("minor_line", {"voltage": "400"}), ("minor_line", {}), ("cable", {"voltage": "63000"}),
    ("cable", {"location": "overhead", "voltage": "90000"}), ("power_line", {"location": "underground"}),
]
SITES = [
    ("plant", {"plant:source": "solar"}, 6_000_000.0), ("plant", {"plant:source": "biomass;gas"}, 2_000.0),
    ("generator", {"generator:source": "solar"}, 5_000.0), ("generator", {"generator:source": "solar"}, 500.0),
    ("generator", {"generator:source": "wind"}, 0.0), ("generator", {"generator:source": "solar"}, 0.0),
    ("generator", {"generator:source": "solar", "location": "rooftop"}, 9_000.0),
    ("substation", {}, 5_000.0), ("substation", {}, 40.0), ("plant", {}, 3_000.0),
]


def tags_table(con, rows):
    con.execute("CREATE OR REPLACE TABLE t (i INTEGER, class VARCHAR, source_tags MAP(VARCHAR, VARCHAR), area_m2 DOUBLE)")
    for i, (cls, tags, *area) in enumerate(rows):
        con.execute("INSERT INTO t VALUES (?, ?, MAP(?::VARCHAR[], ?::VARCHAR[]), ?)", [i, cls, list(tags), list(tags.values()), area[0] if area else 0])


def test_the_line_sql_matches_python(con):
    tags_table(con, LINES)
    got = [v for (v,) in con.execute(f"SELECT {rules.line_class_sql()} FROM t ORDER BY i").fetchall()]
    assert got == [rules.line_class(c, t) for c, t in LINES]


def test_the_site_sql_matches_python(con):
    tags_table(con, SITES)
    got = [v for (v,) in con.execute(f"SELECT {rules.site_group_sql()} FROM t ORDER BY i").fetchall()]
    assert got == [rules.site_group(c, t, a) for c, t, a in SITES]


def test_the_burn_marks_line_cells_and_site_cells(con, tmp_path):
    pixel = sprout.PIXEL
    con.execute("CREATE TABLE seed (subtype VARCHAR, class VARCHAR, source_tags MAP(VARCHAR, VARCHAR), id VARCHAR, name VARCHAR, osm_id VARCHAR, geometry GEOMETRY)")
    west, north = 10.0, -20.0
    rows = [
        ("power_line", {"voltage": "132000"}, f"LINESTRING({west + 2.5 * pixel} {north - 0.5 * pixel}, {west + 2.5 * pixel} {north - 9.5 * pixel})"),
        ("power_line", {"voltage": "400000"}, f"LINESTRING({west + 0.5 * pixel} {north - 5.5 * pixel}, {west + 9.5 * pixel} {north - 5.5 * pixel})"),
        ("plant", {"plant:source": "solar"}, f"POLYGON(({west + 6 * pixel} {north - 6 * pixel}, {west + 9 * pixel} {north - 6 * pixel}, {west + 9 * pixel} {north - 9 * pixel}, {west + 6 * pixel} {north - 9 * pixel}, {west + 6 * pixel} {north - 6 * pixel}))"),
        ("generator", {"generator:source": "wind"}, f"POINT({west + 1.3 * pixel} {north - 1.7 * pixel})"),
    ]
    for i, (cls, tags, wkt) in enumerate(rows):
        con.execute("INSERT INTO seed VALUES ('power', ?, MAP(?::VARCHAR[], ?::VARCHAR[]), ?, NULL, NULL, ST_GeomFromText(?))",
                    [cls, list(tags), list(tags.values()), str(i), wkt])
    bounds = (west, north - 10 * pixel, west + 10 * pixel, north)

    lines_fgb = tmp_path / "lines.fgb"
    assert sprout.burn_file(con, sprout.lines_query("seed"), "voltage", lines_fgb, point_as_cell=False) == 2
    lines = sprout.burn(lines_fgb, bounds, all_touched=True)
    assert lines.shape == (10, 10)
    assert (lines[:, 2] >= 2).all()  # the 132 kV line down column 2
    assert (lines[5, :] == 4).all()  # the 400 kV line across row 5 wins where they cross
    assert lines[0, 0] == 0

    sites_fgb = tmp_path / "sites.fgb"
    # the polygon is 3 × 3 cells; ST_Area_Spheroid of that is far over the minimum generator area, and a plant is kept anyway
    assert sprout.burn_file(con, sprout.sites_query("seed", burn=True), "value", sites_fgb, point_as_cell=True) == 2
    sites = sprout.burn(sites_fgb, bounds, all_touched=False)
    assert (sites[6:9, 6:9] == rules.SITE_VALUES["solar"]).all()
    assert sites[1, 1] == rules.SITE_VALUES["wind"]
    assert int((sites > 0).sum()) == 10


def test_site_properties_carry_the_group_heat_weight():
    props = tiles.properties({"class": "plant", "site_group": "solar", "area_m2": 6449202.4, "name": "Mulilo", "operator": None})
    assert props == {"class": "plant", "group": "solar", "area_m2": 6449202, "name": "Mulilo", "w_solar": 3}


def test_the_heat_weight_has_a_floor_and_a_cap():
    assert tiles.heat_weight(0) == tiles.heat_weight(10_000) == 0.4
    assert tiles.heat_weight(62_500) == 1
    assert tiles.heat_weight(560_000) == 2.9933 and tiles.heat_weight(600_000) == 3


def test_tippecanoe_keeps_every_point_and_sums_every_group(tmp_path):
    args = tiles.tippecanoe_args(tmp_path / "in.geojsons", tmp_path / "out.pmtiles")
    assert "-r1" in args and "--cluster-densest-as-needed" in args and "--cluster-distance=2" in args
    for g in rules.SITE_VALUES:
        assert f"--accumulate-attribute=w_{g}:sum" in args
    assert args[args.index("-Z") + 1] == "2" and args[args.index("-z") + 1] == "14"
    assert tiles.SITE_POINT_MAX_ZOOM == 9 and (tiles.TOP_ZOOM, tiles.SHARE_FULL) == (11, 0.1)


seedmod = load("seed")


def test_the_block_seed_keeps_rows_whose_centre_is_inside(con):
    con.execute("CREATE TABLE src AS SELECT * FROM (VALUES "
                "('a', 'power', 'plant', 9.0, 11.0), ('b', 'power', 'plant', 12.0, 14.0), ('c', 'water', 'dam', 19.5, 20.5)"
                ") AS v(id, subtype, class, xmin, xmax)")
    con.execute("""CREATE TABLE inf AS SELECT id, subtype, class, {'primary': id} AS names, [] :: STRUCT(dataset VARCHAR, record_id VARCHAR)[] AS sources,
                   NULL::VARCHAR AS wikidata, MAP {}::MAP(VARCHAR, VARCHAR) AS source_tags, NULL::DOUBLE AS height,
                   NULL::VARCHAR AS surface, NULL::INTEGER AS level,
                   {'xmin': xmin, 'xmax': xmax, 'ymin': -25.0, 'ymax': -24.0} AS bbox, ST_Point(xmin, -25.0) AS geometry FROM src""")
    def ids(block):
        return {r[0] for r in con.execute(seedmod.block_query("inf", (block[0], -30.0, block[0] + 10, -20.0))).fetchall()}
    # a's centre is 10.0, on the west edge of the 10°E block; b's is 13.0; c's 20.0 belongs to the 20°E block
    assert ids((10.0,)) == {"a", "b"}
    assert ids((20.0,)) == {"c"}
    assert ids((0.0,)) == set()


def site_seed(con, rows):
    con.execute("CREATE OR REPLACE TABLE s (subtype VARCHAR, class VARCHAR, source_tags MAP(VARCHAR, VARCHAR), id VARCHAR, "
                "name VARCHAR, osm_id VARCHAR, bbox STRUCT(xmin DOUBLE, ymin DOUBLE, xmax DOUBLE, ymax DOUBLE), geometry GEOMETRY)")
    for i, (cls, tags, wkt) in enumerate(rows):
        con.execute("INSERT INTO s SELECT 'power', ?, MAP(?::VARCHAR[], ?::VARCHAR[]), ?, NULL, NULL, "
                    "{'xmin': ST_XMin(g), 'ymin': ST_YMin(g), 'xmax': ST_XMax(g), 'ymax': ST_YMax(g)}, g "
                    "FROM (SELECT ST_GeomFromText(?) AS g)", [cls, list(tags), list(tags.values()), str(i), wkt])


def test_a_site_across_a_block_edge_marks_both_sides_and_far_features_are_skipped(con, tmp_path):
    p = sprout.PIXEL
    x0, y0 = 10.0, -20.0  # the edge between two test "blocks" of 10 × 10 cells is at x0
    site_seed(con, [
        ("plant", {"plant:source": "solar"},
         f"POLYGON(({x0 - 3 * p} {y0 - 2 * p}, {x0 + 2 * p} {y0 - 2 * p}, {x0 + 2 * p} {y0 - 5 * p}, {x0 - 3 * p} {y0 - 5 * p}, {x0 - 3 * p} {y0 - 2 * p}))"),
        ("power_line", {"voltage": "400000"}, f"LINESTRING({x0 - 9.5 * p} {y0 - 0.5 * p}, {x0 + 9.5 * p} {y0 - 0.5 * p})"),
        ("power_line", {"voltage": "400000"}, f"LINESTRING({x0 + 50 * p} {y0 - 0.5 * p}, {x0 + 60 * p} {y0 - 0.5 * p})"),
    ])
    seed_file = tmp_path / "seed.parquet"
    con.execute(f"COPY s TO '{seed_file}' (FORMAT parquet)")
    written = []
    west = sprout.burn_block(con, [str(seed_file)], (x0 - 10 * p, y0 - 10 * p, x0, y0), tmp_path, lambda l, f: written.append(("w", l)))
    east = sprout.burn_block(con, [str(seed_file)], (x0, y0 - 10 * p, x0 + 10 * p, y0), tmp_path, lambda l, f: written.append(("e", l)))
    assert west["power-sites"]["marked_cells"] == 9 and east["power-sites"]["marked_cells"] == 6
    assert west["power-lines"]["features"] == 1 and east["power-lines"]["features"] == 1  # the far line is not read
    assert west["power-lines"]["by_value"] == {"extra-high": 10}
    assert sorted(written) == [("e", "power-lines"), ("e", "power-sites"), ("w", "power-lines"), ("w", "power-sites")]


def test_an_empty_block_writes_no_cog(con, tmp_path):
    p = sprout.PIXEL
    site_seed(con, [("power_line", {"voltage": "400000"}, f"LINESTRING(0 0, {p} 0)")])
    seed_file = tmp_path / "seed.parquet"
    con.execute(f"COPY s TO '{seed_file}' (FORMAT parquet)")
    out = sprout.burn_block(con, [str(seed_file)], (50.0, 50.0, 50 + 10 * p, 50 + 10 * p), tmp_path, lambda l, f: pytest.fail("wrote"))
    assert out["power-lines"] == {"features": 0, "marked_cells": 0, "by_value": {}, "bytes": 0, "seconds": out["power-lines"]["seconds"]}


def test_the_recipes_load_from_a_json_copy(tmp_path):
    import json as _json

    copy = tmp_path / "power-lines-2026-10-v1.json"
    copy.write_text(_json.dumps(rules.LINES, default=str))
    loaded = rules.load_recipe(tmp_path / "power-lines-2026-10-v1.yaml")
    assert loaded["sprout"]["bands"]["voltage"]["4"] == "extra-high"
    assert loaded["seed"]["path"] == rules.LINES["seed"]["path"]


def test_the_sprout_plan_weights_power_near_a_block():
    batch = load("batch")
    records = [{"block": "40N_000E", "width": 40000, "height": 40000, "transform": [0, 0.00025, 0, 50, 0, -0.00025],
                "layers": {"power-lines": {"bytes": 7, "features": 1, "marked_cells": 2, "by_value": {"distribution": 2}, "seconds": 1},
                           "power-sites": {"bytes": 0, "features": 0, "marked_cells": 0, "by_value": {}, "seconds": 1}},
                "seconds": 3, "fetch_seconds": 1, "peak_memory_bytes": 5}]
    assert batch.layer_records(records, "power-sites")[0]["bytes"] == 0
    t = batch.totals("sprout", records)
    assert t["power-lines"]["with_data"] == 1 and t["power-sites"]["with_data"] == 0
    assert batch.make_plan("seed", "40N_000E") == {"kind": "seed", "groups": [["40N_000E"]], "pilot": True}
    assert batch.sprout_object("power-sites", "40N_000E", "tif").endswith("sprouts/power-sites/2026-10/v1/blocks/40N_000E.tif")
    assert "/scratch/energy/" in batch.sprout_object("power-sites", "40N_000E", "tif", pilot=True)


@pytest.mark.parametrize(
    "cls, group, area, expected",
    [("plant", "wind", 5_000_000, False), ("plant", "wind", 0, True), ("generator", "wind", 0, True),
     ("plant", "solar", 5_000_000, True), ("substation", "substation", 500, True), ("plant", None, 10, False)],
)
def test_a_wind_plant_outline_is_not_burned(cls, group, area, expected):
    assert rules.burned(cls, group, area) == expected


def test_the_burn_query_leaves_out_a_wind_farm_outline_but_keeps_its_turbines(con, tmp_path):
    p = sprout.PIXEL
    x0, y0 = 10.0, -20.0
    site_seed(con, [
        ("plant", {"plant:source": "wind"},
         f"POLYGON(({x0} {y0}, {x0 + 8 * p} {y0}, {x0 + 8 * p} {y0 - 8 * p}, {x0} {y0 - 8 * p}, {x0} {y0}))"),
        ("generator", {"generator:source": "wind"}, f"POINT({x0 + 2.5 * p} {y0 - 2.5 * p})"),
    ])
    kept = con.execute(f"SELECT class FROM ({sprout.sites_query('s')}) ORDER BY class").fetchall()
    assert kept == [("generator",), ("plant",)]  # both stay in the tiles
    fgb = tmp_path / "sites.fgb"
    assert sprout.burn_file(con, sprout.sites_query("s", burn=True), "value", fgb, point_as_cell=True) == 1
    cells = sprout.burn(fgb, (x0, y0 - 10 * p, x0 + 10 * p, y0), all_touched=False)
    assert int((cells > 0).sum()) == 1 and cells[2, 2] == rules.SITE_VALUES["wind"]


def test_a_wind_farm_outline_keeps_its_card_area_but_adds_no_heat():
    props = tiles.properties({"class": "plant", "site_group": "wind", "area_m2": 52_000_000.0, "name": "Hornsea"})
    assert props["area_m2"] == 52_000_000 and props["w_wind"] == 0.4
    turbine = tiles.properties({"class": "generator", "site_group": "wind", "area_m2": 0.0})
    assert turbine["w_wind"] == 0.4
    solar = tiles.properties({"class": "plant", "site_group": "solar", "area_m2": 1_000_000.0})
    assert solar["w_solar"] == 3


def test_the_sites_archive_names_itself_and_its_attribution(tmp_path):
    args = tiles.tippecanoe_args(tmp_path / "in.geojsons", tmp_path / "out.pmtiles")
    assert args[args.index("-n") + 1] == "power-sites"
    assert "OpenStreetMap" in args[args.index("-A") + 1]


def test_the_tile_and_sites_plans(monkeypatch):
    batch = load("batch")
    empty = {"bytes": 0, "features": 0, "marked_cells": 0, "by_value": {}}
    records = {b: {"block": b, "layers": {"power-lines": dict(empty), "power-sites": dict(empty)}} for b in batch.blocks.all_blocks()}
    records["40N_000E"]["layers"]["power-lines"]["bytes"] = 5
    monkeypatch.setattr(batch, "sprout_records", lambda: records)
    plan = batch.tile_plan("tiles", None)
    assert plan["shards"] and all(s["sources"] == ["40N_000E"] for s in plan["shards"])
    assert "5-16-11" in {s["id"] for s in plan["shards"]}
    seeds = {"40N_000E": {"power_classes": {"plant": 3, "power_pole": 9}}, "30S_020E": {"power_classes": {"power_tower": 4}}}
    monkeypatch.setattr(batch, "seed_records", lambda: seeds)
    assert batch.sites_plan(None)["blocks"] == ["40N_000E"]
    with pytest.raises(SystemExit):
        batch.sites_plan("30S_020E")
    assert batch.sites_dest(batch.sites_plan("40N_000E")).endswith("/tiles/pilot/power-sites-40N_000E.pmtiles")
    assert batch.sites_dest(batch.sites_plan(None)) == rules.SITES["tiles"]["path"]


def test_the_sites_job_runs_on_the_tippecanoe_image():
    batch = load("batch")
    spec = batch.batch_job("gs://b/p/", "sites", 1, "duckdb.whl", False, "x.plan.json")
    container = spec["taskGroups"][0]["taskSpec"]["runnables"][0]["container"]
    assert container["imageUri"] == batch.SITES_IMAGE and "run-sites --plan /tmp/in/x.plan.json" in container["commands"][1]
    tiles_spec = batch.batch_job("gs://b/p/", "merge", 1, "pmtiles.whl", False, "m.plan.json")
    assert "roads/tiles.py merge" in tiles_spec["taskGroups"][0]["taskSpec"]["runnables"][0]["container"]["commands"][1]
    assert "--scratch gs://nature-watch-bucket/scratch/energy/" in tiles_spec["taskGroups"][0]["taskSpec"]["runnables"][0]["container"]["commands"][1]


def test_low_zoom_points_carry_only_the_group_and_weight(con, tmp_path):
    path = tmp_path / "sites.parquet"
    cols = ", ".join(f"NULL::VARCHAR AS {k}" for k in rules.CARD if k != "name")
    con.execute(f"""COPY (
        SELECT 'generator' AS class, 'wind' AS site_group, 0.0 AS area_m2, 'T1' AS name, {cols}, ST_Point(1, 45) AS geometry
        UNION ALL
        SELECT 'plant', 'solar', 1000000.0, 'Park', {cols}, ST_GeomFromText('POLYGON((2 45, 2.01 45, 2.01 45.01, 2 45.01, 2 45))')
    ) TO '{path}' (FORMAT parquet)""")
    features = list(tiles.site_features_from(path, con))
    low = [f for f in features if f["tippecanoe"]["maxzoom"] == tiles.SITE_POINT_MAX_ZOOM]
    high = [f for f in features if f["tippecanoe"]["minzoom"] == tiles.SITE_POINT_MAX_ZOOM + 1]
    assert [f["properties"] for f in low] == [{"group": "wind", "w_wind": 0.4}, {"group": "solar", "w_solar": 3}]
    assert all(f["geometry"]["type"] == "Point" for f in low)
    assert [f["properties"]["name"] for f in high] == ["T1", "Park"] and high[1]["geometry"]["type"] == "Polygon"
