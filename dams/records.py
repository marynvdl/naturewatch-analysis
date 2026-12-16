#!/usr/bin/env python3
"""The dam records of one 10° block (task 02 of Dam Years): the dam_id of each shape, one point and the barrier per
dam, and the source records matched to it. dams/batch.py runs it per block; dams/merge.py joins the blocks.

  python dams/records.py kruger      from the v3 window features in data/water/features/, to data/dams/records/kruger/

Input: the block's home dam rows (water/rules.py DAM_COLUMNS), as water/tiles.py's write_block_features writes them.
Output, in one folder per block:
  shapes.parquet    every reservoir, wall and Global Dam Watch point with its dam_id and role, for the tiles
  dams.parquet      one row per dam: point, counts, barrier signals, the OpenStreetMap name, operator and year
  matches.parquet   (source, key, dam_id, tier, km): Wikidata items and register dams with a position matched here

The rules are model.py's (dam_id, point), barrier.py's (class) and match.py's (Wikidata by tag, name or position).
A register dam with a position lists every dam within match.REGISTER_KM; dams/merge.py chooses one. A dam that
reaches past the block edge can be in two blocks; dams/merge.py keeps one record per dam_id.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import barrier  # noqa: E402  dams/barrier.py
import match  # noqa: E402  dams/match.py
import model  # noqa: E402  dams/model.py

DATA = HERE.parent / "data" / "dams"
OVERTURE_WATER = f"s3://overturemaps-us-west-2/release/2026-10-21.0/theme=base/type=water/*.parquet"
REGISTERS = ("register_us", "register_no")  # with positions; register_za is matched by name in dams/merge.py
NAME_PAD_DEG = match.NAME_KM / match.KM_PER_DEG / 0.2  # the widest box a name match can reach


def year_from_date(text: str | None) -> int | None:
    """The year of an OpenStreetMap start_date such as 1967, 1967-05 or ~1960."""
    m = re.search(r"(1[6-9]\d\d|20[0-2]\d)", text or "")
    return int(m.group(1)) if m else None


def streams_query(source: str, bounds) -> str:
    """The Overture base/water stream and river lines whose bbox meets `bounds`."""
    west, south, east, north = bounds
    kinds = ", ".join(f"'{k}'" for k in barrier.RIVER_KINDS)
    return (f"SELECT geometry FROM {source} WHERE bbox.xmin <= {east} AND bbox.xmax >= {west} "
            f"AND bbox.ymin <= {north} AND bbox.ymax >= {south} AND subtype IN ({kinds}) "
            f"AND ST_GeometryType(geometry)::VARCHAR LIKE '%LINESTRING'")


def load_items(con, path: Path, bounds, pad: float) -> dict[str, dict]:
    """The prepared source rows (dams/sources.py prepare) with a position within `pad` degrees of `bounds`, in the
    shape match.match_targets reads: key as qid, a point and normalised names."""
    from shapely.geometry import Point

    west, south, east, north = bounds
    items = {}
    for key, lon, lat, name, names in con.execute(
            f"SELECT key, lon, lat, name, names FROM read_parquet('{path}') WHERE lon BETWEEN ? AND ? AND lat BETWEEN ? AND ?",
            [west - pad, east + pad, south - pad, north + pad]).fetchall():
        items[key] = {"qid": key, "point": Point(lon, lat),
                      "names": {match.norm(n) for n in [name, *(names or [])]} - {""}}
    return items


def register_candidates(items: dict[str, dict], shapes: list, dam_ids: list[str], roles: list[str]) -> list[dict]:
    """Every dam within REGISTER_KM of a register dam, with the distance to its nearest shape (`km`) and to its nearest
    wall or Global Dam Watch point (`anchor_km`, None past REGISTER_KM). A pond on the shore of a big reservoir is as near
    to the reservoir's outline as its own dam, so dams/merge.py chooses by name, size and wall."""
    from shapely import STRtree

    if not items or not shapes:
        return []
    tree = STRtree(shapes)
    out = []
    for key, item in items.items():
        point = item["point"]
        reach = match.REGISTER_KM / match.KM_PER_DEG / max(math.cos(math.radians(point.y)), 0.2)
        found: dict[str, dict] = {}
        for i in tree.query(point.buffer(reach)):
            d = round(match.km(shapes[i], point), 3)
            if d > match.REGISTER_KM:
                continue
            m = found.setdefault(dam_ids[i], {"key": key, "dam_id": dam_ids[i], "tier": "near", "km": d, "anchor_km": None})
            m["km"] = min(m["km"], d)
            if roles[i] != "reservoir":
                m["anchor_km"] = d if m["anchor_km"] is None else min(m["anchor_km"], d)
        out += found.values()
    return out


def mark_parts(matches: list[dict], targets: dict[str, dict], areas: dict[str, float]) -> None:
    """One Wikidata item on several dams belongs to the first by match.item_order. Another keeps it only as a part
    (`part_of`) when its shapes come within PART_KM of the first's; dams/merge.py drops the rest."""
    by_key: dict[str, list[dict]] = {}
    for m in matches:
        by_key.setdefault(m["key"], []).append(m)
    for group in by_key.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda m: match.item_order(m, areas.get(m["dam_id"])))
        first = group[0]["dam_id"]
        for m in group[1:]:
            near = min(match.km(a, b) for a in targets[first]["shapes"] for b in targets[m["dam_id"]]["shapes"])
            if near <= match.PART_KM:
                m["part_of"] = first


def block_records(con, features: Path, gdw_barriers: str, infra: list[str], sources: Path, bounds, out: Path,
                  streams_source: str | None) -> dict:
    """Write shapes, dams and matches for one block's home dam rows. `streams_source` is a table expression of Overture
    base/water rows (None skips the stream test: the wall-less OpenStreetMap reservoirs stay unknown)."""
    from shapely import wkb

    started = time.perf_counter()
    out.mkdir(parents=True, exist_ok=True)
    shapes_path = out / "shapes.parquet"
    con.execute(f"COPY ({model.ids_query(f'read_parquet({chr(39)}{features}{chr(39)})')}) "
                f"TO '{shapes_path}' (FORMAT parquet, COMPRESSION zstd)")
    shapes = f"read_parquet('{shapes_path}')"
    rows = con.execute(f"""
        SELECT dam_id, role, ST_AsWKB(geometry), ST_Area_Spheroid(geometry) / 1e6, ST_Length_Spheroid(geometry),
               source, name, alt_name, reservoir, operator, start_date, osm_id
        FROM {shapes}""").fetchall()
    dams = {d["dam_id"]: d for d in model.dam_points([r[:5] for r in rows])}

    # names, OpenStreetMap values, shapes for the matches
    walls_by_osm: dict[str, str] = {}
    geoms, geom_ids, geom_roles = [], [], []
    targets: dict[str, dict] = {}
    for dam_id, role, g, _area, _length, source, name, alt, res, operator, start, osm_id in rows:
        d = dams[dam_id]
        d.setdefault("names", set())
        d["names"] |= {n for n in (name, res, *(alt or "").split(";")) if n and n.strip()}
        if source == "osm":
            if name and (d.get("osm_name") is None or role == "wall"):
                d["osm_name"] = name
            if operator and not d.get("osm_operator"):
                d["osm_operator"] = operator
            year = year_from_date(start)
            if year and (d.get("osm_year") is None or year < d["osm_year"]):
                d["osm_year"], d["osm_year_id"] = year, osm_id
        if role == "wall" and osm_id:
            walls_by_osm[osm_id] = dam_id
        geom = wkb.loads(bytes(g))
        geoms.append(geom)
        geom_ids.append(dam_id)
        geom_roles.append(role)
        t = targets.setdefault(dam_id, {"dam_id": dam_id, "names": set(), "shapes": [], "anchors": []})
        t["names"] |= {match.norm(n) for n in (name, res, *(alt or "").split(";"))} - {""}
        t["shapes"].append(geom)
        if role != "reservoir":
            t["anchors"].append(geom)

    # barrier: Global Dam Watch type, walls, and the stream test for the rest
    gdw_ids = [int(k.split(":")[1]) for k in dams if k.startswith("gdw:")]
    gdw = {}
    if gdw_ids:
        con.execute("CREATE OR REPLACE TEMP TABLE block_gdw_ids AS SELECT unnest(?::INTEGER[]) AS id", [gdw_ids])
        gdw = {f"gdw:{i}": (t, s) for i, t, s in con.execute(
            f"SELECT GDW_ID, DAM_TYPE, INSTREAM FROM read_parquet('{gdw_barriers}') "
            f"WHERE GDW_ID IN (SELECT id FROM block_gdw_ids)").fetchall()}
    wall_less = [k for k, d in dams.items() if k not in gdw and not d["walls"] and d["reservoirs"]]
    crosses: set[str] = set()
    streams_read = 0
    if wall_less and streams_source is not None:
        con.execute("CREATE OR REPLACE TEMP TABLE wall_less AS SELECT unnest(?::VARCHAR[]) AS dam_id", [wall_less])
        con.execute(f"CREATE OR REPLACE TEMP TABLE cand AS SELECT dam_id, geometry FROM {shapes} "
                    f"WHERE role = 'reservoir' AND dam_id IN (SELECT dam_id FROM wall_less)")
        reach = con.execute("SELECT ST_XMin(e), ST_YMin(e), ST_XMax(e), ST_YMax(e) FROM "
                            "(SELECT ST_Extent_Agg(geometry) AS e FROM cand)").fetchone()
        con.execute(f"CREATE OR REPLACE TEMP TABLE streams AS {streams_query(streams_source, reach)}")
        streams_read = con.execute("SELECT count(*) FROM streams").fetchone()[0]
        crosses = {r[0] for r in con.execute(
            "SELECT DISTINCT c.dam_id FROM cand c JOIN streams s ON ST_Intersects(c.geometry, s.geometry)").fetchall()}
    for dam_id, d in dams.items():
        gdw_type, instream = gdw.get(dam_id, (None, None))
        d["gdw_type"], d["gdw_instream"] = gdw_type, instream
        d["crosses"] = (dam_id in crosses) if (dam_id in wall_less and streams_source is not None) else None
        d["barrier"] = barrier.classify(gdw_type, instream, d["walls"] > 0, d["crosses"])

    # matches: Wikidata by the wall's tag, name or position; registers with a position by position
    tags = {}
    if infra and walls_by_osm:
        files = "[" + ", ".join(f"'{p}'" for p in infra) + "]"
        con.execute("CREATE OR REPLACE TEMP TABLE wall_osm AS SELECT unnest(?::VARCHAR[]) AS osm_id", [list(walls_by_osm)])
        for osm_id, qid in con.execute(f"SELECT osm_id, wikidata FROM read_parquet({files}) "
                                       f"WHERE wikidata IS NOT NULL AND osm_id IN (SELECT osm_id FROM wall_osm)").fetchall():
            tags[walls_by_osm[osm_id]] = qid
    matches = []
    items = load_items(con, sources / "wikidata.parquet", bounds, NAME_PAD_DEG)
    for m in match.match_targets(list(targets.values()), items, tags):
        matches.append({"source": "wikidata", "key": m["qid"], "dam_id": m["dam_id"], "tier": m["tier"], "km": m["km"]})
    mark_parts(matches, targets, {k: d["area_km2"] or 0.0 for k, d in dams.items()})
    for source in REGISTERS:
        items = load_items(con, sources / f"{source}.parquet", bounds, 0.0)  # a register dam is matched in its own block
        matches += [{"source": source, **m} for m in register_candidates(items, geoms, geom_ids, geom_roles)]

    columns = ("dam_id", "lon", "lat", "placed", "size", "area_km2", "reservoirs", "walls", "gdw_point", "barrier",
               "gdw_type", "gdw_instream", "crosses", "osm_name", "osm_operator", "osm_year", "osm_year_id", "names")
    write_rows(con, out / "dams.parquet", [{c: (sorted(d[c]) if c == "names" else d.get(c)) for c in columns}
                                           for d in dams.values()], DAM_TYPES)
    write_rows(con, out / "matches.parquet", matches, MATCH_TYPES)
    record = {
        "dams": len(dams), "shapes": len(rows),
        "barrier": {k: sum(1 for d in dams.values() if d["barrier"] == k) for k in barrier_values()},
        "wall_less_reservoirs": len(wall_less), "streams_read": streams_read, "crossing": len(crosses),
        "matches": {s: sum(1 for m in matches if m["source"] == s) for s in ("wikidata", *REGISTERS)},
        "seconds": round(time.perf_counter() - started, 1),
    }
    return record


def barrier_values() -> tuple[str, ...]:
    return ("full", "partial", "offstream", "unknown")


DAM_TYPES = {
    "dam_id": "VARCHAR", "lon": "DOUBLE", "lat": "DOUBLE", "placed": "VARCHAR", "size": "DOUBLE", "area_km2": "DOUBLE",
    "reservoirs": "INTEGER", "walls": "INTEGER", "gdw_point": "BOOLEAN", "barrier": "VARCHAR", "gdw_type": "VARCHAR",
    "gdw_instream": "VARCHAR", "crosses": "BOOLEAN", "osm_name": "VARCHAR", "osm_operator": "VARCHAR",
    "osm_year": "INTEGER", "osm_year_id": "VARCHAR", "names": "VARCHAR[]",
}
MATCH_TYPES = {"source": "VARCHAR", "key": "VARCHAR", "dam_id": "VARCHAR", "tier": "VARCHAR", "km": "DOUBLE", "anchor_km": "DOUBLE", "part_of": "VARCHAR"}


def write_rows(con, dest: Path, rows: list[dict], types: dict[str, str]) -> None:
    """Rows as Parquet with fixed column types, also when there are none."""
    lines = dest.with_suffix(".jsonl")
    lines.write_text("".join(json.dumps(r) + "\n" for r in rows))
    columns = ", ".join(f"{k}: '{v}'" for k, v in types.items())
    if rows:
        source = f"read_json('{lines}', format = 'newline_delimited', columns = {{{columns}}})"
    else:
        source = "(SELECT " + ", ".join(f"NULL::{v} AS {k}" for k, v in types.items()) + " WHERE false)"
    con.execute(f"COPY (SELECT * FROM {source}) TO '{dest}' (FORMAT parquet, COMPRESSION zstd)")
    lines.unlink()


def window(name: str) -> dict:
    """A sample window from its v3 features, without the stream read unless data/water/basewater/<name>.parquet is
    there, against the prepared sources in data/dams/sources/."""
    import yaml

    con = model.connect()
    boxes = {b["name"]: b for b in yaml.safe_load((HERE.parent / "water" / "boxes.yaml").read_text())["boxes"]}
    rivers = HERE.parent / "data" / "water" / "basewater" / f"{name}.parquet"
    record = block_records(
        con, model.features_path(name), str(HERE.parent / "data" / "water" / "gdw-seed" / "barriers.parquet"),
        [str(HERE.parent / "data" / "water" / "infra" / f"{name}.parquet")], DATA / "sources",
        tuple(boxes[name]["bounds"]), DATA / "records" / name,
        f"read_parquet('{rivers}')" if rivers.exists() else None)
    print(json.dumps(record))
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name")
    window(parser.parse_args().name)


if __name__ == "__main__":
    main()
