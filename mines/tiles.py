#!/usr/bin/env python3
"""The Mines tiles: one vector archive, layer `mines`, with overlapping footprints merged.

  python mines/tiles.py mpumalanga      data/mines/tiles/mines-mpumalanga.pmtiles, from the window features

The global archive is built from the seed blocks by `python mines/batch.py submit tiles`, with the same code.

The rules are the recipe's tiles.merge block, chosen by the user on 6 December 2026. A cluster is a set of footprints
joined by overlaps (meeting in more than a shared edge). It is drawn as its union, split into parts by the earliest
dated `since` of the footprints covering each part, as the sprout dates a cell; a part is undated only where no dated
footprint covers it. Parts are split by kind too: each place takes the first of kind_order among the footprints covering
it, so a dump inside a mine outline is its own part. Each part carries `sources` (the sprout's bits of the footprints
meeting it), `kind` and `since`, and from CARD_MIN_ZOOM the cluster's names, operators, resources and merged area.
Each cluster is one dot to POINT_MAX_ZOOM, on its largest part, with the cluster's sources and earliest `since`, and the
largest part's kind.
A cluster belongs to the block that holds its bbox centre (roads/blocks.py of_point).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "roads"))
sys.path.insert(0, str(ROOT / "tiles"))

sys.path.append(str(HERE))

import blocks  # noqa: E402  roads/blocks.py
import pyramid  # noqa: E402
import rules  # noqa: E402  mines/rules.py
import seed as roads_seed  # noqa: E402

DATA = ROOT / "data" / "mines"
MIN_ZOOM = rules.TILES["min_zoom"]
MAX_ZOOM = rules.TILES["max_zoom"]
POINT_MAX_ZOOM = rules.TILES["layers"]["mines"]["point_max_zoom"]
CARD_MIN_ZOOM = rules.TILES["layers"]["mines"]["card_min_zoom"]
MERGE = rules.TILES["merge"]
KIND_ORDER = tuple(MERGE["kind_order"])
CARD = tuple(MERGE["card"])
ALWAYS = ("sources", "kind", "since")
UNDATED = 9999  # sorts an undated footprint after every dated one
ATTRIBUTION = "; ".join(s["attribution"] for s in rules.RECIPE["sources"].values())


def clean(props: dict) -> dict:
    return {k: v for k, v in props.items() if v is not None and v != ""}


def connect():
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    return con


def bit_sql() -> str:
    """The sprout's `sources` bit of a seed row."""
    cases = " ".join(
        f"WHEN source = '{s}'" + (f" AND kind = '{k}'" if k else "") + f" THEN {b}" for (s, k), b in rules.BITS.items())
    return f"CASE {cases} ELSE 0 END"


def kind_rank_sql() -> str:
    return "CASE kind " + " ".join(f"WHEN '{k}' THEN {i}" for i, k in enumerate(KIND_ORDER)) + f" ELSE {len(KIND_ORDER)} END"


def _list(column: str) -> str:
    """The distinct non-empty values of a column, sorted and joined by '; '."""
    return f"array_to_string(list_sort(list_distinct(list({column}) FILTER (WHERE {column} IS NOT NULL AND {column} <> ''))), '; ')"


def load(con, rows: str) -> int:
    """Table m_rows from seed rows (source, kind, since, name, operator, resource, geometry). Returns the row count."""
    con.execute(f"""CREATE OR REPLACE TEMP TABLE m_rows AS
        SELECT row_number() OVER () AS id, source, kind, since, name, operator, resource, {bit_sql()} AS bit,
               {kind_rank_sql()} AS rank, ST_MakeValid(geometry) AS geometry FROM {rows}""")
    return con.execute("SELECT count(*) FROM m_rows").fetchone()[0]


def cluster(con) -> dict[int, list[int]]:
    """Table m_clusters (id, cluster, home): the footprints joined by overlaps, and the block of each cluster's bbox
    centre. Returns the clusters by home block."""
    # Bounding boxes first, as a range join: DuckDB 2.0 runs ST_Intersects in a join as a nested loop (123 s for the
    # 18,085 rows around the pilot blocks, against 0.1 s this way).
    con.execute("""CREATE OR REPLACE TEMP TABLE m_box AS SELECT id, ST_XMin(geometry) AS x0, ST_XMax(geometry) AS x1,
        ST_YMin(geometry) AS y0, ST_YMax(geometry) AS y1 FROM m_rows""")
    pairs = con.execute("""SELECT c.a, c.b FROM (
            SELECT a.id AS a, b.id AS b FROM m_box a JOIN m_box b
            ON a.x0 <= b.x1 AND a.x1 >= b.x0 AND a.y0 <= b.y1 AND a.y1 >= b.y0 AND a.id < b.id) c
        JOIN m_rows ra ON ra.id = c.a JOIN m_rows rb ON rb.id = c.b
        WHERE ST_Intersects(ra.geometry, rb.geometry) AND NOT ST_Touches(ra.geometry, rb.geometry)""").fetchall()
    ids = [i for (i,) in con.execute("SELECT id FROM m_rows ORDER BY id").fetchall()]
    parent = {i: i for i in ids}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in pairs:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    roots = [find(i) for i in ids]
    con.execute("CREATE OR REPLACE TEMP TABLE m_member AS SELECT unnest(?::BIGINT[]) AS id, unnest(?::BIGINT[]) AS cluster",
                [ids, roots])
    centres = con.execute("""SELECT c.cluster, (min(ST_XMin(r.geometry)) + max(ST_XMax(r.geometry))) / 2,
            (min(ST_YMin(r.geometry)) + max(ST_YMax(r.geometry))) / 2
        FROM m_member c JOIN m_rows r USING (id) GROUP BY c.cluster ORDER BY c.cluster""").fetchall()
    homes: dict[str, list[int]] = {}
    for c, x, y in centres:
        homes.setdefault(blocks.of_point(x, y), []).append(c)
    return homes


def parts(con, clusters: list[int]) -> None:
    """Tables m_parts (cluster, since, sources, kind, geometry) and m_card (cluster, names, operators, resources,
    area_km2, dot and its sources, kind and since) for these clusters."""
    con.execute("CREATE OR REPLACE TEMP TABLE m_keep AS SELECT unnest(?::BIGINT[]) AS cluster", [clusters])
    con.execute("""CREATE OR REPLACE TEMP TABLE m AS
        SELECT r.*, c.cluster FROM m_rows r JOIN m_member c USING (id) JOIN m_keep USING (cluster)""")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE m_years AS
        SELECT row_number() OVER () AS yid, cluster, since, coalesce(since, {UNDATED}) AS key, ST_Union_Agg(geometry) AS geometry
        FROM m GROUP BY cluster, since""")
    # Where a year leads: its footprints' union less the union of every earlier year's in the cluster.
    con.execute("""CREATE OR REPLACE TEMP TABLE m_ycut AS
        SELECT g.yid, any_value(g.cluster) AS cluster, any_value(g.since) AS since,
               ST_CollectionExtract(CASE WHEN count(h.yid) = 0 THEN any_value(g.geometry)
                                         ELSE ST_Difference(any_value(g.geometry), ST_Union_Agg(h.geometry)) END, 3) AS geometry
        FROM m_years g LEFT JOIN m_years h ON h.cluster = g.cluster AND h.key < g.key
        GROUP BY g.yid""")
    # Where a kind leads: its footprints' union less the union of every kind before it in kind_order.
    con.execute("""CREATE OR REPLACE TEMP TABLE m_kinds AS
        SELECT row_number() OVER () AS kid, cluster, kind, rank, ST_Union_Agg(geometry) AS geometry
        FROM m GROUP BY cluster, kind, rank""")
    con.execute("""CREATE OR REPLACE TEMP TABLE m_kcut AS
        SELECT g.kid, any_value(g.cluster) AS cluster, any_value(g.kind) AS kind,
               ST_CollectionExtract(CASE WHEN count(h.kid) = 0 THEN any_value(g.geometry)
                                         ELSE ST_Difference(any_value(g.geometry), ST_Union_Agg(h.geometry)) END, 3) AS geometry
        FROM m_kinds g LEFT JOIN m_kinds h ON h.cluster = g.cluster AND h.rank < g.rank
        GROUP BY g.kid""")
    # A part is where one year and one kind both lead.
    con.execute("""CREATE OR REPLACE TEMP TABLE m_cut AS
        SELECT row_number() OVER () AS pid, y.cluster, y.since, k.kind,
               CASE WHEN ST_Equals(y.geometry, k.geometry) THEN y.geometry
                    ELSE ST_CollectionExtract(ST_Intersection(y.geometry, k.geometry), 3) END AS geometry
        FROM m_ycut y JOIN m_kcut k ON k.cluster = y.cluster
             AND ST_Intersects(y.geometry, k.geometry) AND NOT ST_Touches(y.geometry, k.geometry)""")
    con.execute("""CREATE OR REPLACE TEMP TABLE m_parts AS
        SELECT p.cluster, p.since, p.kind, bit_or(m.bit) AS sources, any_value(p.geometry) AS geometry,
               ST_Area_Spheroid(any_value(p.geometry)) / 1e6 AS km2
        FROM m_cut p JOIN m ON m.cluster = p.cluster
             AND ST_Intersects(m.geometry, p.geometry) AND NOT ST_Touches(m.geometry, p.geometry)
        WHERE NOT ST_IsEmpty(p.geometry)
        GROUP BY p.pid, p.cluster, p.since, p.kind""")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE m_card AS
        SELECT c.cluster, c.names, c.operators, c.resources, c.sources, a.kind, c.since,
               round(a.km2, 3) AS area_km2, a.dot
        FROM (SELECT cluster, {_list('name')} AS names, {_list('operator')} AS operators, {_list('resource')} AS resources,
                     bit_or(bit) AS sources, min(since) AS since FROM m GROUP BY cluster) c
        JOIN (SELECT cluster, sum(km2) AS km2, arg_max(kind, km2) AS kind, ST_PointOnSurface(arg_max(geometry, km2)) AS dot
              FROM m_parts GROUP BY cluster) a
        USING (cluster)""")


def merged_features(con, clusters: list[int]):
    """A dot per cluster, then each part twice: without and with the card."""
    parts(con, clusters)
    for row in con.execute("SELECT sources, kind, since, ST_AsGeoJSON(dot) FROM m_card ORDER BY cluster").fetchall():
        yield {"type": "Feature", "properties": clean(dict(zip(ALWAYS, row[:3]))), "geometry": json.loads(row[3]),
               "tippecanoe": {"layer": "mines", "minzoom": MIN_ZOOM, "maxzoom": POINT_MAX_ZOOM}}
    for row in con.execute(f"""SELECT p.sources, p.kind, p.since, {', '.join('c.' + k for k in CARD)}, ST_AsGeoJSON(p.geometry)
            FROM m_parts p JOIN m_card c USING (cluster) ORDER BY p.cluster, coalesce(p.since, {UNDATED}), p.kind""").fetchall():
        always = clean(dict(zip(ALWAYS, row[:3])))
        shape = json.loads(row[-1])
        yield {"type": "Feature", "properties": always, "geometry": shape,
               "tippecanoe": {"layer": "mines", "minzoom": POINT_MAX_ZOOM + 1, "maxzoom": CARD_MIN_ZOOM - 1}}
        yield {"type": "Feature", "properties": {**always, **clean(dict(zip(CARD, row[3:-1])))}, "geometry": shape,
               "tippecanoe": {"layer": "mines", "minzoom": CARD_MIN_ZOOM, "maxzoom": MAX_ZOOM}}


def counts(con) -> dict:
    """Footprints, clusters and parts in the last parts() call, and the area drawn before and after the merge."""
    footprints, summed = con.execute("SELECT count(*), sum(ST_Area_Spheroid(geometry)) / 1e6 FROM m").fetchone()
    clusters, merged = con.execute("SELECT count(*), sum(area_km2) FROM m_card").fetchone()
    return {"footprints": footprints, "clusters": clusters, "parts": con.execute("SELECT count(*) FROM m_parts").fetchone()[0],
            "footprint_km2": round(summed or 0, 1), "merged_km2": round(merged or 0, 1)}


def features(name: str):
    """A window's merged features: every cluster of the window rows, wherever its home block."""
    con = connect()
    load(con, f"read_parquet('{DATA / 'features' / f'{name}.parquet'}')")
    homes = cluster(con)
    yield from merged_features(con, [c for cs in homes.values() for c in cs])


def tippecanoe_args(source: Path, dest: Path) -> list[str]:
    return [
        "tippecanoe", "-o", str(dest), "--force", "-Z", str(MIN_ZOOM), "-z", str(MAX_ZOOM),
        "-n", "mines", "-N", "Mines (mines)", "-A", ATTRIBUTION,
        "--drop-densest-as-needed", "--extend-zooms-if-still-dropping", "--detect-shared-borders",
        "--simplification=4", "-P", "--quiet", str(source),
    ]


def build(name: str) -> dict:
    started = time.perf_counter()
    work = DATA / "work" / f"mines-{name}.geojsons"
    work.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with work.open("w") as handle:
        for feature in features(name):
            handle.write(json.dumps(feature) + "\n")
            count += 1
    dest = DATA / "tiles" / f"mines-{name}.pmtiles"
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(tippecanoe_args(work, dest), check=True)
    by_zoom: dict[int, dict] = {}
    for (z, _x, _y), data in pyramid.read_archive(dest):
        stat = by_zoom.setdefault(z, {"tiles": 0, "bytes": 0, "largest": 0})
        stat["tiles"] += 1
        stat["bytes"] += len(data)
        stat["largest"] = max(stat["largest"], len(data))
    record = {
        "archive": dest.name, "features_written": count, "bytes": dest.stat().st_size,
        "zooms": {str(z): by_zoom[z] for z in sorted(by_zoom)},
        "wall_seconds": round(time.perf_counter() - started, 1), "peak_memory_bytes": roads_seed.peak_memory_bytes(),
    }
    print(json.dumps(record))
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name")
    build(parser.parse_args().name)


if __name__ == "__main__":
    main()
