#!/usr/bin/env python3
"""The Oil and Gas seed rows and sprouts for a window, and the same rules for a 10° block (oil_gas/batch.py).

  python oil_gas/sprout.py features niger_delta   data/oil_gas/features/{pipelines,sites}-<name>.parquet
  python oil_gas/sprout.py window niger_delta     data/oil_gas/sprout/{pipelines,oil-gas-sites}-<name>.tif

The rules are in the two recipes (oil_gas/rules.py). They read `src`, a map from a source's stem (gem_oil, gem_gas,
gem_lng, osm, or an OGIM layer) to a DuckDB table expression, with the stems that hold no row left out: the window's
files (window_sources), or the global sources and the Energy seed cut to a block and its margin (oil_gas/batch.py).

Pipelines. Every GEM, OGIM and OpenStreetMap line the status and tag rules keep. Untagged OpenStreetMap lines join
within UNTAGGED_WITHIN_M of an oil or gas feature. Built lines are then merged, rank by rank: the parts of a line
within MERGE_M of a line of an earlier rank are cut away, and parts shorter than MIN_PART_M dropped. A kept OSM or OGIM
line takes the attributes of the GEM segment that runs within MERGE_M of it along the largest share of its length, when
that share is at least MATCH_SHARE. Proposed lines are not merged. Distances are in metres, in an azimuthal
equidistant projection centred on the window (on the block in the global run).

Sites. Every OGIM well, facility and flare of the recipe's kinds, and every GEM LNG terminal unit the status rule
keeps; an OGIM LNG facility within LNG_REPLACE_M of a GEM unit is dropped.

Sprouts, uint8 COGs on the stats grid with no nodata. `pipelines`: `sources`, a bit per source of the built lines
touching the cell, and `since`. `oil-gas-sites`: `kind`, the first kind in the recipe's order among the built sites in
the cell, and `since`. `since` is the earliest dated year, as year - 1900, 0 where none is dated.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from osgeo import gdal

HERE = Path(__file__).parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "roads"))
sys.path.append(str(HERE))

import rules  # noqa: E402  oil_gas/rules.py
import seed as roads_seed  # noqa: E402  roads/seed.py: connect, peak memory
import sprout as roads_sprout  # noqa: E402  roads/sprout.py: grid snapping, COG options

gdal.UseExceptions()

DATA = ROOT / "data" / "oil_gas"
WINDOWS = DATA / "windows"
PIXEL = 0.00025
ORIGIN = (-180.0, 90.0)
PIPE_COLUMNS = ("source", "source_id", "fuel", "kind", "status", "proposed", "name", "owner", "parent", "since",
                "route_accuracy", "gem_id")
SITE_COLUMNS = ("source", "source_id", "kind", "name", "operator", "owner", "status", "proposed", "since")


def load_box(name: str) -> dict:
    import yaml  # not on Batch, which runs blocks

    return {b["name"]: b for b in yaml.safe_load((HERE / "boxes.yaml").read_text())["boxes"]}[name]


def local_crs(bounds) -> str:
    """An azimuthal equidistant projection centred on the bounds, in metres."""
    west, south, east, north = bounds
    return (f"+proj=aeqd +lat_0={(south + north) / 2} +lon_0={(west + east) / 2} +datum=WGS84 +units=m +no_defs")


STEMS = ("gem_oil", "gem_gas", "gem_lng", "osm", "Oil_and_Natural_Gas_Pipelines", "Oil_and_Natural_Gas_Fields",
         *rules.SITE_KINDS.values())


def present(con, sources: dict[str, str]) -> dict[str, str]:
    """The stems whose table holds a row."""
    return {stem: sql for stem, sql in sources.items()
            if con.execute(f"SELECT EXISTS (SELECT 1 FROM {sql})").fetchone()[0]}


def window_sources(con, name: str) -> dict[str, str]:
    """The window's files, from oil_gas/seed.py windows."""
    files = {stem: WINDOWS / f"{stem}-{name}.parquet" for stem in STEMS}
    return present(con, {stem: f"read_parquet('{path}')" for stem, path in files.items() if path.exists()})


def to_local(expr: str, crs: str) -> str:
    return f"ST_Transform({expr}, 'EPSG:4326', '{crs}')"


def to_lonlat(expr: str, crs: str) -> str:
    return f"ST_Transform({expr}, '{crs}', 'EPSG:4326')"


def fuel_sql(expr: str) -> str:
    e = f"upper(coalesce({expr}, ''))"
    return (f"CASE WHEN {e} LIKE '%NGL%' OR {e} LIKE '%LPG%' OR {e} LIKE '%VOLATILE%' THEN 'ngl' "
            f"WHEN {e} LIKE '%OIL%' OR {e} LIKE '%CRUDE%' OR {e} LIKE '%PETROLEUM%' OR {e} LIKE '%PRODUCT%' "
            f"OR {e} LIKE '%FUEL%' OR {e} LIKE '%DIESEL%' OR {e} LIKE '%GASOLINE%' OR {e} LIKE '%CONDENSATE%' THEN 'oil' "
            f"WHEN {e} LIKE '%GAS%' OR {e} LIKE '%METHANE%' OR {e} LIKE '%LNG%' OR {e} LIKE '%HYDROCARBON%' THEN 'gas' "
            f"END")


def line_kind_sql(expr: str) -> str:
    e = f"upper(coalesce({expr}, ''))"
    return (f"CASE WHEN {e} LIKE '%GATHERING%' OR {e} LIKE '%FLOWLINE%' OR {e} LIKE '%DISCHARGE%' THEN 'gathering' "
            f"WHEN {e} LIKE '%TRANSMISSION%' THEN 'transmission' ELSE 'other' END")


CAND_COLUMNS = (*PIPE_COLUMNS, "rank", "g")


def candidates(con, src: dict[str, str], crs: str, bounds) -> None:
    """Table `cand`: every line the status and tag rules keep, clipped to the bounds, in local metres, with its rank."""
    parts = []
    for stem in ("gem_oil", "gem_gas"):
        if stem in src:
            status, proposed = rules.gem_status()
            parts.append(f"""
                SELECT 'gem' AS source, ProjectID::VARCHAR || '/' || coalesce(SegmentName, '') AS source_id,
                       {fuel_sql('Fuel')} AS fuel, 'transmission' AS kind, {status} AS status, {proposed} AS proposed,
                       nullif(trim(PipelineName || CASE WHEN coalesce(SegmentName, '') NOT IN ('', 'N/A')
                              THEN ' (' || SegmentName || ')' ELSE '' END), '') AS name,
                       nullif(Owner, '') AS owner, nullif(Parent, '') AS parent, {rules.year_sql('StartYear1')} AS since,
                       RouteAccuracy AS route_accuracy, ProjectID::VARCHAR AS gem_id,
                       CASE WHEN RouteAccuracy IN ({rules.quoted(rules.GEM_ACCURATE)}) THEN 'gem_accurate' ELSE 'gem' END AS rank,
                       {to_local('geometry', crs)} AS g
                FROM {src[stem]} WHERE geometry IS NOT NULL AND {status} IS NOT NULL""")
    if "Oil_and_Natural_Gas_Pipelines" in src:
        status, proposed = rules.ogim_status()
        parts.append(f"""
            SELECT 'ogim', OGIM_ID::VARCHAR, {fuel_sql("COMMODITY || ' ' || FAC_TYPE")}, {line_kind_sql("FAC_TYPE || ' ' || COMMODITY")},
                   {status}, {proposed}, nullif(nullif(FAC_NAME, 'N/A'), ''), nullif(nullif(OPERATOR, 'N/A'), ''), NULL,
                   {rules.year_sql('INSTALL_DATE')}, NULL, NULL, 'ogim', {to_local('geometry', crs)}
            FROM {src['Oil_and_Natural_Gas_Pipelines']} WHERE geometry IS NOT NULL AND {status} IS NOT NULL
              AND {rules.ogim_line_kept()}""")
    if "osm" in src:
        sub = rules.osm_substance()
        parts.append(f"""
            SELECT 'osm', osm_id, {fuel_sql(sub)}, CASE lower(coalesce(source_tags['usage'], ''))
                       WHEN 'transmission' THEN 'transmission' WHEN 'gathering' THEN 'gathering' ELSE 'other' END,
                   'operating', false, name, source_tags['operator'], NULL, {rules.year_sql("source_tags['start_date']")},
                   NULL, NULL, CASE WHEN {sub} = '' THEN 'osm_untagged' ELSE 'osm' END, {to_local('geometry', crs)}
            FROM {src['osm']} WHERE class = 'pipeline' AND ({sub} = '' OR {sub} IN ({rules.quoted(rules.OSM_OIL_GAS)}))""")
    if not parts:
        parts.append(f"SELECT 'gem', '', '', '', '', false, '', '', '', 0, '', '', '', {to_local('ST_Point(0, 0)', crs)} "
                     f"WHERE false")
    # Every part names its columns, so the union does not depend on which sources a window or block holds.
    named = " UNION ALL ".join(f"SELECT * FROM ({part}) AS t({', '.join(CAND_COLUMNS)})" for part in parts)
    env = to_local("ST_MakeEnvelope({}, {}, {}, {})".format(*bounds), crs)
    con.execute(f"""
        CREATE OR REPLACE TABLE cand AS
        SELECT row_number() OVER () AS id, * FROM (
            SELECT * EXCLUDE (g), unnest(ST_Dump(ST_Intersection(g, {env}))).geom AS g
            FROM ({named}) WHERE ST_Intersects(g, {env}))""")
    con.execute("DELETE FROM cand WHERE ST_GeometryType(g)::VARCHAR NOT LIKE '%LINESTRING'")


def marks(con, src: dict[str, str], crs: str) -> None:
    """Table `marks`: every oil and gas feature an untagged OpenStreetMap line may lie near."""
    parts = ["SELECT g FROM cand WHERE rank <> 'osm_untagged' AND NOT proposed"]
    for stem in ("Oil_and_Natural_Gas_Fields", "gem_lng", *rules.SITE_KINDS.values()):
        if stem in src:
            parts.append(f"SELECT {to_local('geometry', crs)} FROM {src[stem]} WHERE geometry IS NOT NULL")
    con.execute("CREATE OR REPLACE TABLE marks AS " + " UNION ALL ".join(parts))


def untagged_rule(con) -> dict:
    """Drop the untagged OpenStreetMap lines with no oil or gas feature within UNTAGGED_WITHIN_M."""
    con.execute(f"""
        CREATE OR REPLACE TABLE near_mark AS
        SELECT DISTINCT u.id
        FROM (SELECT id, g, {box_sql('g')} FROM cand WHERE rank = 'osm_untagged') u
        JOIN (SELECT g, {box_sql('g')} FROM marks) m ON {near_sql(rules.UNTAGGED_WITHIN_M)}
        WHERE ST_Distance(u.g, m.g) <= {rules.UNTAGGED_WITHIN_M}""")
    before = con.execute("SELECT count(*) FROM cand WHERE rank = 'osm_untagged'").fetchone()[0]
    con.execute("DELETE FROM cand WHERE rank = 'osm_untagged' AND id NOT IN (SELECT id FROM near_mark)")
    con.execute("UPDATE cand SET rank = 'osm' WHERE rank = 'osm_untagged'")
    kept = con.execute("SELECT count(*) FROM near_mark").fetchone()[0]
    return {"untagged": before, "untagged_kept": kept}


PARALLEL = "least(abs(a.bearing - b.bearing) % 180, 180 - abs(a.bearing - b.bearing) % 180)"


def box_sql(g: str) -> str:
    return f"ST_XMin({g}) AS x0, ST_XMax({g}) AS x1, ST_YMin({g}) AS y0, ST_YMax({g}) AS y1"


def near_sql(m: float, a: str = "u", b: str = "m") -> str:
    """Boxes of a and b within m of each other: a range join. DuckDB runs ST_Intersects in a join as a nested loop."""
    return (f"{a}.x0 <= {b}.x1 + {m} AND {a}.x1 >= {b}.x0 - {m} AND {a}.y0 <= {b}.y1 + {m} AND {a}.y1 >= {b}.y0 - {m}")


def segments_sql(lines: str) -> str:
    """The pieces of `lines` (id, g) at most SEGMENT_M long, with their bearing in degrees."""
    return f"""
        SELECT id, i, n, s, degrees(atan2(ST_X(ST_EndPoint(s)) - ST_X(ST_StartPoint(s)),
                                       ST_Y(ST_EndPoint(s)) - ST_Y(ST_StartPoint(s)))) AS bearing, {box_sql('s')}
        FROM (
            SELECT id, i, n, ST_LineSubstring(g, i / n, (i + 1) / n) AS s
            FROM (SELECT id, g, n, unnest(generate_series(0, n::BIGINT - 1)) AS i
                  FROM (SELECT id, g, greatest(ceil(ST_Length(g) / {rules.SEGMENT_M}), 1)::DOUBLE AS n FROM {lines}))
        )"""


def merge(con) -> None:
    """Table `kept`: the built lines after the rank-by-rank cut, one row per part. A piece of a line is cut where a
    piece of a kept line of an earlier rank lies within MERGE_M and runs within MAX_ANGLE_DEG of its bearing. Each run
    of consecutive pieces left is one part, cut from the line itself: joining the pieces with ST_LineMerge depends on
    their end points being equal to the last bit, which they are on macOS but not always on Linux."""
    con.execute("CREATE OR REPLACE TABLE kept AS SELECT * FROM cand WHERE false")
    con.execute("CREATE OR REPLACE TABLE kseg (s GEOMETRY, bearing DOUBLE, x0 DOUBLE, x1 DOUBLE, y0 DOUBLE, y1 DOUBLE)")
    for rank in rules.RANK:
        lines = f"(SELECT * FROM cand WHERE rank = '{rank}' AND NOT proposed)"
        con.execute(f"CREATE OR REPLACE TABLE seg AS {segments_sql(lines)}")
        con.execute(f"""
            CREATE OR REPLACE TABLE gone AS
            SELECT DISTINCT a.id, a.i FROM seg a JOIN kseg b ON {near_sql(rules.MERGE_M, 'a', 'b')}
            WHERE ST_Distance(a.s, b.s) <= {rules.MERGE_M} AND {PARALLEL} <= {rules.MAX_ANGLE_DEG}""")
        con.execute(f"""
            INSERT INTO kept
            SELECT c.* EXCLUDE (g, part), part AS g FROM (
                SELECT c.*, CASE WHEN r.id IS NULL THEN c.g ELSE ST_LineSubstring(c.g, r.a, r.b) END AS part
                FROM {lines} c LEFT JOIN (
                    SELECT id, min(i) / any_value(n) AS a, (max(i) + 1) / any_value(n) AS b
                    FROM (SELECT id, i, n, i - row_number() OVER (PARTITION BY id ORDER BY i) AS run
                          FROM seg WHERE (id, i) NOT IN (SELECT (id, i) FROM gone)
                            AND id IN (SELECT id FROM gone))
                    GROUP BY id, run
                ) r USING (id)
                WHERE c.id NOT IN (SELECT id FROM gone) OR r.id IS NOT NULL
            ) c
            WHERE ST_GeometryType(part)::VARCHAR LIKE '%LINESTRING' AND ST_Length(part) >= {rules.MIN_PART_M}""")
        con.execute(f"""
            INSERT INTO kseg SELECT s, bearing, x0, x1, y0, y1
            FROM ({segments_sql(f"(SELECT id, g FROM kept WHERE rank = '{rank}')")})""")


def match_gem(con) -> int:
    """Give each kept OSM or OGIM line the attributes of the GEM segment whose pieces run beside the largest share of
    its pieces, within MERGE_M and MAX_ANGLE_DEG, when that share is at least MATCH_SHARE."""
    con.execute("CREATE OR REPLACE TABLE kept AS SELECT row_number() OVER () AS kid, * FROM kept")
    con.execute(f"""
        CREATE OR REPLACE TABLE gseg AS
        {segments_sql("(SELECT id, g FROM cand WHERE source = 'gem' AND NOT proposed)")}""")
    con.execute(f"CREATE OR REPLACE TABLE mseg AS {segments_sql('(SELECT kid AS id, g FROM kept WHERE source <> ' + chr(39) + 'gem' + chr(39) + ')')}")
    con.execute(f"""
        CREATE OR REPLACE TABLE gem_match AS
        WITH pairs AS (
            SELECT a.id AS kid, b.id AS gid, count(DISTINCT a.i) AS n
            FROM mseg a JOIN gseg b ON {near_sql(rules.MERGE_M, 'a', 'b')}
            WHERE ST_Distance(a.s, b.s) <= {rules.MERGE_M} AND {PARALLEL} <= {rules.MAX_ANGLE_DEG}
            GROUP BY 1, 2
        ), pieces AS (SELECT id AS kid, count(*) AS total FROM mseg GROUP BY 1)
        SELECT kid, arg_max(gid, n) AS gid, max(n) / any_value(total) AS share
        FROM pairs JOIN pieces USING (kid) GROUP BY kid""")
    con.execute(f"""
        UPDATE kept SET name = coalesce(kept.name, c.name), owner = coalesce(kept.owner, c.owner), parent = c.parent,
               status = c.status, since = coalesce(kept.since, c.since), fuel = coalesce(kept.fuel, c.fuel),
               kind = 'transmission', gem_id = c.gem_id, route_accuracy = c.route_accuracy
        FROM gem_match m JOIN cand c ON c.id = m.gid
        WHERE kept.kid = m.kid AND m.share >= {rules.MATCH_SHARE}""")
    return con.execute(f"SELECT count(*) FROM gem_match WHERE share >= {rules.MATCH_SHARE}").fetchone()[0]


BBOX = "{'xmin': ST_XMin(geometry), 'ymin': ST_YMin(geometry), 'xmax': ST_XMax(geometry), 'ymax': ST_YMax(geometry)} AS bbox"


def build_pipelines(con, src: dict[str, str], bounds, crs: str) -> dict:
    """Tables `cand` and `kept` for the lines in the bounds, after the rules."""
    candidates(con, src, crs, bounds)
    marks(con, src, crs)
    record = untagged_rule(con)
    merge(con)
    record["gem_matched"] = match_gem(con)
    return record


def write_pipelines(con, crs: str, dest: Path, clip=None) -> None:
    """The kept and proposed lines as GeoParquet with a bbox column. With clip (lon/lat bounds), only their parts in
    it: a block keeps the parts of the lines that lie in it, and its neighbours the rest."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    cols = ", ".join(PIPE_COLUMNS)
    rows = f"""
        SELECT {cols}, {to_lonlat('g', crs)} AS geometry FROM kept
        UNION ALL
        SELECT {cols}, {to_lonlat('g', crs)} FROM cand WHERE proposed"""
    if clip is not None:
        env = "ST_MakeEnvelope({}, {}, {}, {})".format(*clip)
        rows = f"""
            SELECT * EXCLUDE (part), part AS geometry FROM (
                SELECT * EXCLUDE (geometry), unnest(ST_Dump(ST_Intersection(geometry, {env}))).geom AS part
                FROM ({rows}) WHERE ST_Intersects(geometry, {env}))
            WHERE ST_GeometryType(part)::VARCHAR LIKE '%LINESTRING'"""
    con.execute(f"""
        COPY (SELECT *, {BBOX} FROM ({rows}) ORDER BY source, source_id)
        TO '{dest}' (FORMAT parquet, COMPRESSION zstd)""")


def pipeline_counts(con, dest: Path) -> list:
    return con.execute(
        f"SELECT source, proposed, count(*), round(sum(ST_Length_Spheroid(geometry)) / 1e3, 1), count(since), "
        f"count(gem_id) FROM read_parquet('{dest}') GROUP BY ALL ORDER BY ALL").fetchall()


def pipelines(con, name: str, bounds) -> dict:
    crs = local_crs(bounds)
    record = build_pipelines(con, window_sources(con, name), bounds, crs)
    dest = DATA / "features" / f"pipelines-{name}.parquet"
    write_pipelines(con, crs, dest)
    record["rows"] = pipeline_counts(con, dest)
    record["candidate_km"] = con.execute(
        "SELECT rank, proposed, round(sum(ST_Length(g)) / 1e3, 1) FROM cand GROUP BY ALL ORDER BY ALL").fetchall()
    return record


def build_sites(con, src: dict[str, str], crs: str) -> int:
    """Table `site_rows`: the sites of every stem in src. Returns the OGIM LNG facilities a GEM unit replaced."""
    parts = []
    for kind, layer in rules.SITE_KINDS.items():
        if layer not in src:
            continue
        if kind == "well":
            since = f"coalesce({rules.year_sql('SPUD_DATE')}, {rules.year_sql('COMP_DATE')})"
        elif kind == "flare":
            since = rules.flare_since_sql()
        else:
            since = rules.year_sql("INSTALL_DATE")
        parts.append(f"""
            SELECT 'ogim' AS source, OGIM_ID::VARCHAR AS source_id, '{kind}' AS kind,
                   nullif(nullif(FAC_NAME, 'N/A'), '') AS name, nullif(nullif(OPERATOR, 'N/A'), '') AS operator,
                   NULL::VARCHAR AS owner, nullif(OGIM_STATUS, 'N/A') AS status, false AS proposed, {since} AS since,
                   ST_PointOnSurface(geometry) AS geometry
            FROM {src[layer]} WHERE geometry IS NOT NULL""")
    lng = src.get("gem_lng")
    if lng:
        status, proposed = rules.gem_status(rules=rules.LNG)
        parts.append(f"""
            SELECT 'gem', UnitID::VARCHAR, 'lng', nullif(trim(TerminalName || CASE WHEN coalesce(UnitName, '') NOT IN ('', 'N/A')
                       THEN ' (' || UnitName || ')' ELSE '' END), ''), nullif(Operator, ''), nullif(Owner, ''),
                   {status}, {proposed}, {rules.year_sql('ActualStartYear')}, geometry
            FROM {lng} WHERE geometry IS NOT NULL AND {status} IS NOT NULL""")
    if not parts:
        parts.append("SELECT NULL::VARCHAR AS source, NULL::VARCHAR AS source_id, NULL::VARCHAR AS kind, "
                     "NULL::VARCHAR AS name, NULL::VARCHAR AS operator, NULL::VARCHAR AS owner, NULL::VARCHAR AS status, "
                     "false AS proposed, NULL::INTEGER AS since, ST_Point(0, 0) AS geometry WHERE false")
    # Every part names its columns, so the union does not depend on which sources a window or block holds.
    named = " UNION ALL ".join(f"SELECT * FROM ({part}) AS t({', '.join(SITE_COLUMNS)}, geometry)" for part in parts)
    con.execute("CREATE OR REPLACE TABLE site_rows AS " + named)
    replaced = 0
    if lng:
        replaced = con.execute(f"""
            DELETE FROM site_rows s WHERE s.source = 'ogim' AND s.kind = 'lng' AND EXISTS (
                SELECT 1 FROM site_rows g WHERE g.source = 'gem'
                AND ST_DWithin({to_local('s.geometry', crs)}, {to_local('g.geometry', crs)}, {rules.LNG_REPLACE_M}))
        """).fetchone()[0]
    return replaced


def write_sites(con, dest: Path, inside: str = "true") -> None:
    """The sites as GeoParquet with a bbox column; `inside` is a SQL test on `geometry` (a block's half-open box)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    con.execute(f"COPY (SELECT {', '.join(SITE_COLUMNS)}, geometry, {BBOX} FROM site_rows WHERE {inside} "
                f"ORDER BY kind, source_id) TO '{dest}' (FORMAT parquet, COMPRESSION zstd)")


def site_counts(con, dest: Path) -> list:
    return con.execute(f"SELECT kind, source, proposed, count(*), count(since), min(since) FROM read_parquet('{dest}') "
                       f"GROUP BY ALL ORDER BY ALL").fetchall()


def sites(con, name: str, bounds) -> dict:
    replaced = build_sites(con, window_sources(con, name), local_crs(bounds))
    dest = DATA / "features" / f"sites-{name}.parquet"
    write_sites(con, dest)
    return {"ogim_lng_replaced": replaced, "rows": site_counts(con, dest)}


def command_features(name: str) -> dict:
    started = time.perf_counter()
    con = roads_seed.connect()
    bounds = load_box(name)["bounds"]
    record = {"box": name, "pipelines": pipelines(con, name, bounds), "sites": sites(con, name, bounds)}
    record.update(wall_seconds=round(time.perf_counter() - started, 1), peak_memory_bytes=roads_seed.peak_memory_bytes())
    return record


def grid_dataset(bounds):
    west, north, cols, rows = roads_sprout.snapped(bounds, PIXEL, ORIGIN)
    target = gdal.GetDriverByName("MEM").Create("", cols, rows, 1, gdal.GDT_Byte)
    target.SetGeoTransform((west, PIXEL, 0, north, 0, -PIXEL))
    target.SetProjection("EPSG:4326")
    target.GetRasterBand(1).Fill(0)
    return target


def burn(con, query: str, bounds, value_sql: str, work: Path, all_touched: bool) -> np.ndarray | None:
    """Rasterize `query`'s rows with `value_sql` as the value, in the query's order, so the last row written wins."""
    src = work / "burn.fgb"
    src.unlink(missing_ok=True)
    if not con.execute(f"SELECT count(*) FROM ({query})").fetchone()[0]:
        return None
    con.execute(f"COPY (SELECT {value_sql} AS value, geometry FROM ({query})) TO '{src}' "
                f"(FORMAT GDAL, DRIVER 'FlatGeobuf', LAYER_CREATION_OPTIONS 'SPATIAL_INDEX=NO')")
    target = grid_dataset(bounds)
    vector = gdal.OpenEx(str(src), gdal.OF_VECTOR)
    gdal.Rasterize(target, vector, options=gdal.RasterizeOptions(
        layers=[vector.GetLayer(0).GetName()], attribute="value", allTouched=all_touched))
    vector = None
    values = target.GetRasterBand(1).ReadAsArray()
    src.unlink(missing_ok=True)
    return values


def burn_since(con, features: str, bounds, work: Path, all_touched: bool, shape) -> np.ndarray:
    since = burn(con, f"SELECT since, geometry FROM {features} WHERE since IS NOT NULL ORDER BY since DESC",
                 bounds, f"since - {rules.SINCE_OFFSET}", work, all_touched)
    return since if since is not None else np.zeros(shape, dtype=np.uint8)


def write_cog(bands: list[tuple[str, np.ndarray, dict]], bounds, dest: Path) -> int:
    west, north, cols, rows = roads_sprout.snapped(bounds, PIXEL, ORIGIN)
    mem = gdal.GetDriverByName("MEM").Create("", cols, rows, len(bands), gdal.GDT_Byte)
    mem.SetGeoTransform((west, PIXEL, 0, north, 0, -PIXEL))
    mem.SetProjection("EPSG:4326")
    for i, (band_name, values, meta) in enumerate(bands, 1):
        band = mem.GetRasterBand(i)
        band.WriteArray(values)
        band.SetDescription(band_name)
        for k, v in meta.items():
            band.SetMetadataItem(k, v)
    dest.parent.mkdir(parents=True, exist_ok=True)
    gdal.Translate(str(dest), mem, format="COG", creationOptions=roads_sprout.COG_OPTIONS)
    return dest.stat().st_size


def burn_pipelines(con, pipes: str, bounds, work: Path) -> tuple[np.ndarray, np.ndarray]:
    """`sources` and `since` for the built lines of `pipes`, a table expression."""
    _, _, cols, rows = roads_sprout.snapped(bounds, PIXEL, ORIGIN)
    built = f"(SELECT * FROM {pipes} WHERE NOT proposed)"
    sources = np.zeros((rows, cols), dtype=np.uint8)
    for source, bit in rules.PIPE_BITS.items():
        mask = burn(con, f"SELECT geometry FROM {built} WHERE source = '{source}'", bounds, "1", work, True)
        if mask is not None:
            mask *= np.uint8(bit)
            np.bitwise_or(sources, mask, out=sources)
            del mask
    return sources, burn_since(con, built, bounds, work, True, (rows, cols))


def burn_sites(con, site_rows: str, bounds, work: Path) -> tuple[np.ndarray, np.ndarray]:
    """`kind` and `since` for the built sites of `site_rows`, a table expression."""
    _, _, cols, rows = roads_sprout.snapped(bounds, PIXEL, ORIGIN)
    built = f"(SELECT * FROM {site_rows} WHERE NOT proposed)"
    # The kind that wins a cell is written last: the recipe's order, reversed.
    order = " ".join(f"WHEN '{k}' THEN {i}" for i, k in enumerate(reversed(list(rules.SITE_CODES))))
    codes = " ".join(f"WHEN '{k}' THEN {c}" for k, c in rules.SITE_CODES.items())
    kind = burn(con, f"SELECT kind, geometry FROM {built} ORDER BY CASE kind {order} END", bounds,
                f"CASE kind {codes} END", work, False)
    kind = kind if kind is not None else np.zeros((rows, cols), dtype=np.uint8)
    return kind, burn_since(con, built, bounds, work, False, (rows, cols))


def values(band: np.ndarray) -> dict[str, int]:
    found, counts = np.unique(band, return_counts=True)
    return {str(int(v)): int(c) for v, c in zip(found, counts) if v}


def pipelines_cog(sources: np.ndarray, since: np.ndarray, bounds, dest: Path) -> int:
    return write_cog([("sources", sources, {"bits": json.dumps(rules.PIPE_BITS)}),
                      ("since", since, {"values": "year - 1900; 0 none dated"})], bounds, dest)


def sites_cog(kind: np.ndarray, since: np.ndarray, bounds, dest: Path) -> int:
    return write_cog([("kind", kind, {"values": json.dumps(rules.SITE_CODES)}),
                      ("since", since, {"values": "year - 1900; 0 none dated"})], bounds, dest)


def command_window(name: str) -> dict:
    started = time.perf_counter()
    bounds = load_box(name)["bounds"]
    con = roads_seed.connect()
    work = DATA / "sprout"
    work.mkdir(parents=True, exist_ok=True)
    record = {"box": name}
    sources, since = burn_pipelines(con, f"read_parquet('{DATA / 'features' / f'pipelines-{name}.parquet'}')", bounds, work)
    record["pipelines"] = {
        "cog_bytes": pipelines_cog(sources, since, bounds, work / f"pipelines-{name}.tif"),
        "cells": int((sources > 0).sum()), "dated_cells": int((since > 0).sum()), "sources_values": values(sources)}
    kind, since = burn_sites(con, f"read_parquet('{DATA / 'features' / f'sites-{name}.parquet'}')", bounds, work)
    record["sites"] = {
        "cog_bytes": sites_cog(kind, since, bounds, work / f"oil-gas-sites-{name}.tif"),
        "cells": int((kind > 0).sum()), "dated_cells": int((since > 0).sum()), "kind_values": values(kind)}
    record.update(wall_seconds=round(time.perf_counter() - started, 1), peak_memory_bytes=roads_seed.peak_memory_bytes())
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("cmd", choices=["features", "window"])
    parser.add_argument("name")
    args = parser.parse_args()
    run = command_features if args.cmd == "features" else command_window
    print(json.dumps(run(args.name), indent=1, default=str))


if __name__ == "__main__":
    main()
