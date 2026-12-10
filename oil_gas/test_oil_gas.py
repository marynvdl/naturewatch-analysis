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


# ---- the global run: oil_gas/batch.py ----------------------------------------------------------


batch = _load("batch")


def test_a_pilot_plan_runs_each_block_as_its_own_task():
    plan = batch.make_plan("seed", "00N_000E,30N_110W")
    assert plan == {"kind": "seed", "groups": [["00N_000E"], ["30N_110W"]], "pilot": True}


def test_the_seed_weights_cover_every_block_and_count_the_margin():
    weights = batch.seed_weights({"30N_110W": {"weight": 1000.0}}, {"30N_100W": {"by_subtype": {"utility": 5000}}})
    assert len(weights) == 648 and min(weights.values()) == 100
    assert weights["30N_110W"] == 1000 + 100 + 100  # its own lines and its neighbour's utility rows
    assert weights["40N_120W"] == 1000 * 0.05 + 100  # a neighbour's lines, for the margin
    groups = batch.blocks.groups(weights, batch.TASKS, 100.0)
    assert sum(len(g) for g in groups) == 648 and len(groups) <= batch.TASKS


def test_the_sprout_weights_count_neighbours_and_skip_empty_blocks():
    weights = batch.sprout_weights({"30N_110W": {"rows": 10}}, {"30N_110W": {"rows": 5}})
    assert weights["30N_110W"] == weights["40N_100W"] == 200_015
    assert weights["00N_000E"] == 0


def test_the_margin_holds_every_cut_and_is_clamped_to_the_world():
    west, south, east, north = batch.region((0.0, 60.0, 10.0, 70.0))
    assert south == pytest.approx(60 - 10_000 / 111_320)
    # At 70°N a degree of longitude is about 38 km, so the margin is wider there.
    assert east - 10 == pytest.approx(10_000 / (111_320 * np.cos(np.radians(70))))
    assert batch.region((170.0, 80.0, 180.0, 90.0))[2:] == (180.0, 90.0)
    assert batch.MARGIN_M >= 3 * rules.MERGE_M and batch.MARGIN_M >= 2 * rules.UNTAGGED_WITHIN_M


def test_a_point_on_a_block_edge_is_in_one_block(con):
    def inside(block, x, y):
        sql = batch.in_block_sql(batch.blocks.bounds(block), "g")
        return con.execute(f"SELECT {sql} FROM (SELECT ST_Point({x}, {y}) AS g)").fetchone()[0]

    assert inside("00N_010E", 10, 5) and not inside("00N_000E", 10, 5)
    assert inside("80N_170E", 180, 90)


def test_the_neighbour_filter_keeps_rows_that_reach_the_block(con, tmp_path):
    path = tmp_path / "rows.parquet"
    con.execute(f"""COPY (SELECT * FROM (VALUES ('in', {{'xmin': 1.0, 'ymin': 1.0, 'xmax': 2.0, 'ymax': 2.0}}),
        ('touching', {{'xmin': 10.0, 'ymin': 1.0, 'xmax': 11.0, 'ymax': 2.0}}),
        ('far', {{'xmin': 10.5, 'ymin': 1.0, 'xmax': 11.0, 'ymax': 2.0}})) t(name, bbox)) TO '{path}'""")
    kept = con.execute(f"SELECT name FROM {batch.rb.neighbour_filter([str(path)], (0.0, 0.0, 10.0, 10.0), 0.001)} "
                       f"ORDER BY 1").fetchall()
    assert kept == [("in",), ("touching",)]


def _source_files(con, tmp_path):
    """An OpenStreetMap gas line from 9.5°E to 10.5°E at 5°N, across the edge of 00N_000E and 00N_010E, and an OGIM
    line 100 m north of it: the OGIM line is cut in both blocks, and the OpenStreetMap line kept in two parts."""
    osm, ogim = tmp_path / "osm.parquet", tmp_path / "ogim.parquet"
    box = "{'xmin': ST_XMin(geometry), 'ymin': ST_YMin(geometry), 'xmax': ST_XMax(geometry), 'ymax': ST_YMax(geometry)}"
    con.execute(f"""COPY (SELECT 'w1' AS id, 'utility' AS subtype, 'pipeline' AS class, 'Gas line' AS name,
        'w1' AS osm_id, MAP {{'substance': 'gas'}} AS source_tags, *, {box} AS bbox
        FROM (SELECT ST_GeomFromText('LINESTRING (9.5 5, 10.5 5)') AS geometry)) TO '{osm}'""")
    con.execute(f"""COPY (SELECT 1 AS OGIM_ID, 'N/A' AS FAC_NAME, 'GAS TRANSMISSION' AS FAC_TYPE,
        'OPERATIONAL' AS OGIM_STATUS, 'N/A' AS OPERATOR, '1900-01-01' AS INSTALL_DATE, 'GAS' AS COMMODITY, *,
        {box} AS geometry_bbox FROM (SELECT ST_GeomFromText('LINESTRING (9.5 5.0009, 10.5 5.0009)') AS geometry))
        TO '{ogim}'""")
    return {"Oil_and_Natural_Gas_Pipelines": str(ogim)}, [str(osm)]


def test_a_line_merged_across_a_block_edge_is_stored_once(con, tmp_path):
    files, osm = _source_files(con, tmp_path)
    rows = []
    for block in ("00N_000E", "00N_010E"):
        result = batch.write_block(con, files, osm, block, tmp_path)
        assert result["pipelines"]["by_source"] == {"osm": 1}  # the OGIM line is cut on both sides of the edge
        assert result["oil-gas-sites"]["rows"] == 0
        rows += con.execute(f"SELECT ST_XMin(geometry), ST_XMax(geometry), ST_Length_Spheroid(geometry) "
                            f"FROM read_parquet('{tmp_path / 'pipelines' / f'{block}.parquet'}')").fetchall()
    assert [(round(a, 6), round(b, 6)) for a, b, _ in rows] == [(9.5, 10.0), (10.0, 10.5)]
    whole = con.execute("SELECT ST_Length_Spheroid(ST_GeomFromText('LINESTRING (9.5 5, 10.5 5)'))").fetchone()[0]
    assert sum(km for *_, km in rows) == pytest.approx(whole, rel=1e-6)


def test_a_cut_line_keeps_each_run_whole(con):
    """A wavy 5 km line, cut where a line of an earlier rank runs beside its middle, is kept as two parts cut from the
    line itself, not as the 100 m pieces of each run."""
    wavy = ", ".join(f"{x} {37 * np.sin(x / 311):.6f}" for x in range(0, 5001, 50))
    _cand(con, [
        ("ogim", "ogim", False, f"LINESTRING ({wavy})", None),
        ("osm", "osm", False, "LINESTRING (2000 0, 3000 0)", None),
    ])
    sprout.merge(con)
    parts = con.execute("SELECT round(ST_Length(g)) FROM kept WHERE source = 'ogim' ORDER BY ST_XMin(g)").fetchall()
    assert len(parts) == 2 and 1000 < parts[0][0] < 2000 and 1000 < parts[1][0] < 2000


def test_a_block_with_only_a_gem_terminal_keeps_its_columns(con, tmp_path):
    """The sites of a block with a GEM LNG unit and no OGIM site: the union names its columns whichever part is first."""
    lng = tmp_path / "lng.parquet"
    box = "{'xmin': ST_XMin(geometry), 'ymin': ST_YMin(geometry), 'xmax': ST_XMax(geometry), 'ymax': ST_YMax(geometry)}"
    con.execute(f"""COPY (SELECT 'U1' AS UnitID, 'Bay terminal' AS TerminalName, 'Train 1' AS UnitName, 'Op' AS Operator,
        'Owner' AS Owner, 'operating' AS Status, '2011' AS ActualStartYear, *, {box} AS geometry_bbox
        FROM (SELECT ST_Point(5.0, 5.0) AS geometry)) TO '{lng}'""")
    result = batch.write_block(con, {"gem_lng": str(lng)}, [], "00N_000E", tmp_path)
    assert result["oil-gas-sites"]["by_kind"] == {"lng": 1}
    assert result["pipelines"]["rows"] == 0


# ---- the tiles: oil_gas/tiles.py and the tiles job ------------------------------------------------


tiles = batch.tiles_module()


def _seed_files(con, tmp_path: Path) -> dict[str, list[str]]:
    """Two blocks of seed rows, as oil_gas/sprout.py writes them: a line in each, a well and a flare."""
    pipes = ("SELECT 'osm' AS source, 'w1' AS source_id, 'gas' AS fuel, 'gathering' AS kind, NULL::VARCHAR AS status, "
             "false AS proposed, 'Line A' AS name, NULL::VARCHAR AS owner, NULL::VARCHAR AS parent, 2001 AS since, "
             "NULL::VARCHAR AS route_accuracy, NULL::VARCHAR AS gem_id, ST_GeomFromText('LINESTRING (5 5, 5.1 5.1)') AS geometry")
    proposed = ("SELECT 'gem' AS source, 'P2' AS source_id, 'oil' AS fuel, 'transmission' AS kind, 'proposed' AS status, "
                "true AS proposed, 'Line B' AS name, 'Owner' AS owner, 'Parent' AS parent, NULL::INTEGER AS since, "
                "'high' AS route_accuracy, 'P2' AS gem_id, ST_GeomFromText('LINESTRING (15 5, 15.1 5.1)') AS geometry")
    sites = ("SELECT 'ogim' AS source, s AS source_id, k AS kind, NULL::VARCHAR AS name, 'Op' AS operator, NULL::VARCHAR AS owner, "
             "'active' AS status, false AS proposed, y AS since, ST_Point(x, 5.0) AS geometry "
             "FROM (VALUES ('1', 'well', 1990, 5.05), ('2', 'flare', NULL, 15.05)) t(s, k, y, x)")
    files: dict[str, list[str]] = {"pipelines": [], "sites": []}
    for stem, sql in (("pipelines", pipes), ("pipelines", proposed), ("sites", sites)):
        path = tmp_path / f"{stem}-{len(files[stem])}.parquet"
        con.execute(f"COPY ({sql}) TO '{path}'")
        files[stem].append(str(path))
    return files


def _features(con, files, layer) -> list[dict]:
    import io
    import json

    handle = io.StringIO()
    tiles.write_layer(con, layer, files, handle)
    return [json.loads(line) for line in handle.getvalue().splitlines()]


def test_a_block_and_a_window_of_the_same_rows_write_the_same_features(con, tmp_path):
    files = _seed_files(con, tmp_path)
    window = tmp_path / "window.parquet"
    con.execute(f"COPY (SELECT * FROM read_parquet({files['pipelines']})) TO '{window}'")
    by_block = _features(con, files["pipelines"], "pipelines")
    assert by_block == _features(con, [str(window)], "pipelines")
    assert len(by_block) == 4  # two lines, two features each


def test_wells_start_at_their_zoom_and_the_card_at_the_card_zoom(con, tmp_path):
    files = _seed_files(con, tmp_path)
    wells, sites = _features(con, files["sites"], "wells"), _features(con, files["sites"], "sites")
    assert [f["tippecanoe"] for f in wells] == [{"minzoom": 9, "maxzoom": 9}, {"minzoom": 10, "maxzoom": 13}]
    assert [f["tippecanoe"]["minzoom"] for f in sites] == [2, 10]
    assert wells[0]["properties"] == {"since": 1990, "status": "active"}
    assert wells[1]["properties"] == {"since": 1990, "status": "active", "operator": "Op"}
    assert sites[0]["properties"] == {"kind": "flare"}  # undated: no `since`, shown every year


def test_a_proposed_line_carries_proposed_and_its_card_from_the_card_zoom(con, tmp_path):
    files = _seed_files(con, tmp_path)
    low, card = _features(con, files["pipelines"], "pipelines")[2:]
    assert low["properties"] == {"fuel": "oil", "kind": "transmission", "source": "gem", "proposed": 1}
    assert card["properties"] == {**low["properties"], "name": "Line B", "status": "proposed", "owner": "Owner",
                                  "parent": "Parent"}
    built = _features(con, files["pipelines"], "pipelines")[0]
    assert "proposed" not in built["properties"]


def test_the_tiles_plan_reads_every_block_with_a_row_in_either_seed():
    pipes = {b: {"rows": 0} for b in batch.blocks.all_blocks()}
    sites = {b: {"rows": 0} for b in batch.blocks.all_blocks()}
    pipes["50N_120W"], sites["30N_100W"] = {"rows": 3}, {"rows": 7}
    plan = batch.tiles_plan(None, pipes, sites)
    assert plan == {"kind": "tiles", "blocks": ["50N_120W", "30N_100W"], "pilot": False}
    assert batch.tiles_plan("00N_000E,30N_110W") == {"kind": "tiles", "blocks": ["00N_000E", "30N_110W"], "pilot": True}
    del sites["10S_020E"]
    with pytest.raises(SystemExit):
        batch.tiles_plan(None, pipes, sites)


def test_a_pilot_archive_goes_to_scratch_and_the_full_one_to_the_recipe():
    assert batch.tiles_dest({"blocks": ["00N_000E"], "pilot": True}).startswith(batch.scratch())
    assert batch.tiles_dest({"blocks": [], "pilot": False}) == "gs://nature-watch-tiles/oil-gas/2026-10/v1/oil-gas.pmtiles"


def test_the_tiles_job_runs_on_the_tippecanoe_image_with_the_tile_code():
    spec = batch.batch_job("gs://x/", "tiles", 1, "duckdb.whl", True, "plan.json")
    task = spec["taskGroups"][0]["taskSpec"]
    assert task["runnables"][0]["container"]["imageUri"] == batch.rb.VECTOR_IMAGE
    assert "oil_gas/tiles.py" in batch.TILE_CODE_FILES and "tiles/pyramid.py" in batch.TILE_CODE_FILES


def test_each_layer_is_its_own_run_and_the_join_names_every_source():
    for layer in ("pipelines", "sites", "wells"):
        args = tiles.tippecanoe_args(layer, Path("in.geojsons"), Path("out.pmtiles"))
        assert args[args.index("-l") + 1] == layer
        assert (args[args.index("-Z") + 1], args[args.index("-z") + 1]) == ("2", "13")
    assert "--simplification=4" in tiles.tippecanoe_args("pipelines", Path("a"), Path("b"))
    assert "-r1" in tiles.tippecanoe_args("wells", Path("a"), Path("b"))
    join = tiles.tile_join_args([Path("p.pmtiles"), Path("s.pmtiles"), Path("w.pmtiles")], Path("oil-gas.pmtiles"))
    assert join[join.index("-n") + 1] == "oil-gas" and join[-3:] == ["p.pmtiles", "s.pmtiles", "w.pmtiles"]
    attribution = join[join.index("-A") + 1]
    for source in ("Global Oil Infrastructure Tracker", "Global Gas Infrastructure Tracker", "OGIM v3.1",
                   "OpenStreetMap contributors"):
        assert source in attribution


def test_the_window_build_joins_three_layers(con, tmp_path):
    """build_archive on a tiny seed: one archive with every layer, zooms 2–13."""
    import shutil

    if not (shutil.which("tippecanoe") and shutil.which("tile-join")):
        pytest.skip("no Tippecanoe")
    files = _seed_files(con, tmp_path)
    dest = tmp_path / "oil-gas.pmtiles"
    built = tiles.build_archive(con, files, tmp_path / "work", dest)
    assert {k: v["rows"] for k, v in built["layers"].items()} == {"pipelines": 2, "sites": 1, "wells": 1}
    assert [layer["id"] for layer in tiles.metadata(dest)["vector_layers"]] == ["pipelines", "sites", "wells"]
    assert min(map(int, tiles.zoom_stats(dest))) == 2 and max(map(int, tiles.zoom_stats(dest))) == 13
