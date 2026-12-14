#!/usr/bin/env python3
"""Join the block records (dams/records.py) into one record per dam, with its year from the first source that has one,
the card values, and its country. Task 02 of Dam Years.

  python dams/merge.py data/dams/records/kruger data/dams/records/orange --out data/dams/merged/windows

Reads, besides the block folders: the Global Dam Watch seed (data/water/gdw-seed/barriers.parquet) and the prepared
sources and countries (data/dams/sources/, dams/sources.py prepare). Writes to --out:
  dams.parquet     the rows of the Supabase `dams` table: every dam with a name, a year or Global Dam Watch data
  index.parquet    every dam: dam_id, point, point_max_zoom, area_km2, since, barrier, named; the tiles read it
  summary.json     the counts

The rules (cookbook/recipes/dam-records-v1.yaml):
- A dam in two blocks is one: its counts and area are summed, and the better point is kept (a reservoir's over a
  wall's over the Global Dam Watch point, then the larger).
- A register dam with a position, or a Wikidata item matched by position, goes to its nearest dam; a dam keeps its
  nearest. A dam's Wikidata item is its wall's tag, else a name match, else the nearest by position.
- South Africa's register (no positions) matches by name among the dams inside South Africa (match.za_by_name).
- The year is the first of YEAR_ORDER; with none, a Global Dam Watch "built before" year goes to before_year.
- A card value is the first source that has one, in the order of FIELD_ORDER.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import barrier  # noqa: E402
import match  # noqa: E402
import model  # noqa: E402

DATA = HERE.parent / "data" / "dams"
GDW = HERE.parent / "data" / "water" / "gdw-seed" / "barriers.parquet"
LAST_YEAR = 2026  # a later year is a plan, not a build
YEAR_ORDER = ("register_za", "register_us", "register_no", "gdw", "osm", "wikidata")
SOURCE_IDS = {  # the Supabase sources rows (naturewatch-app supabase/migrations/20261214120000_dams.sql)
    "register_za": "dws-registered-dams", "register_us": "usace-nid", "register_no": "nve-dams",
    "gdw": "global-dam-watch", "osm": "openstreetmap", "wikidata": "wikidata",
}
REGISTERS = ("register_za", "register_us", "register_no")
FIELD_ORDER = {
    "name": ("gdw", "osm", *REGISTERS, "wikidata"),
    "river": (*REGISTERS, "gdw", "wikidata"),
    "height_m": (*REGISTERS, "gdw", "wikidata"),
    "capacity_mcm": (*REGISTERS, "gdw", "wikidata"),
    "power_mw": ("gdw",),
    "main_use": (*REGISTERS, "gdw", "wikidata"),
    "operator": ("osm", "wikidata"),
    "owner": (*REGISTERS, "wikidata"),
    "wikipedia": ("wikidata",),
}
OSM_TYPES = {"n": "node", "w": "way", "r": "relation"}
TIER_RANK = {"tag": 0, "name": 1, "near": 2}
ROW_COLUMNS = ("dam_id", "name", "other_names", "river", "iso3", "since", "before_year", "year_source", "year_url",
               "barrier", "height_m", "capacity_mcm", "power_mw", "main_use", "operator", "owner", "wikipedia")


def tidy(text) -> str | None:
    """Trimmed text, with an all-capitals register value in title case; None when empty."""
    if text is None:
        return None
    text = " ".join(str(text).split())
    if not text:
        return None
    return text.title() if text.isupper() and len(text) > 3 else text


def positive(value) -> float | None:
    """A Global Dam Watch number, None for its -99 and 0 placeholders."""
    return float(value) if value is not None and value > 0 else None


def built(year) -> int | None:
    return int(year) if year and 1000 < year <= LAST_YEAR else None


def osm_url(osm_id: str | None) -> str | None:
    if not osm_id or osm_id[0] not in OSM_TYPES:
        return None
    return f"https://www.openstreetmap.org/{OSM_TYPES[osm_id[0]]}/{osm_id[1:]}"


def merge_blocks(blocks: list[dict]) -> dict[str, dict]:
    """One record per dam_id from the block rows (dams.parquet rows as dicts)."""
    out: dict[str, dict] = {}
    for b in blocks:
        d = out.get(b["dam_id"])
        if d is None:
            out[b["dam_id"]] = {**b, "names": set(b["names"] or []), "blocks": 1}
            continue
        d["blocks"] += 1
        better = (model.PLACED_RANK[b["placed"]], -(b["size"] or 0)) < (model.PLACED_RANK[d["placed"]], -(d["size"] or 0))
        if better:
            d.update({k: b[k] for k in ("lon", "lat", "placed", "size")})
        for k in ("reservoirs", "walls"):
            d[k] += b[k]
        if b["area_km2"]:
            d["area_km2"] = round((d["area_km2"] or 0) + b["area_km2"], 4)
        d["gdw_point"] = d["gdw_point"] or b["gdw_point"]
        d["names"] |= set(b["names"] or [])
        for k in ("gdw_type", "gdw_instream", "osm_name", "osm_operator"):
            d[k] = d[k] or b[k]
        if b["crosses"] is not None:
            d["crosses"] = bool(d["crosses"]) or b["crosses"]
        if b["osm_year"] and (d["osm_year"] is None or b["osm_year"] < d["osm_year"]):
            d["osm_year"], d["osm_year_id"] = b["osm_year"], b["osm_year_id"]
    for d in out.values():
        if d["blocks"] > 1:  # the walls or crossing may be in the other block
            d["barrier"] = barrier.classify(d["gdw_type"], d["gdw_instream"], d["walls"] > 0, d["crosses"])
        d["point_max_zoom"] = model.point_max_zoom(d["area_km2"], d["lat"])
    return out


def resolve_matches(matches: list[dict]) -> dict[str, dict[str, dict]]:
    """{source: {dam_id: match}}. A key matched by position goes to its nearest dam; a dam keeps its best match:
    the lowest tier (tag, name, near), then the nearest."""
    near_best: dict[tuple[str, str], dict] = {}
    kept = []
    for m in matches:
        if m["tier"] == "near":
            k = (m["source"], m["key"])
            if k not in near_best or m["km"] < near_best[k]["km"]:
                near_best[k] = m
        else:
            kept.append(m)
    kept += near_best.values()
    out: dict[str, dict[str, dict]] = {}
    for m in kept:
        per = out.setdefault(m["source"], {})
        prev = per.get(m["dam_id"])
        if prev is None or (TIER_RANK[m["tier"]], m["km"]) < (TIER_RANK[prev["tier"]], prev["km"]):
            per[m["dam_id"]] = m
    return out


def read_rows(con, sql: str, params=None) -> list[dict]:
    cur = con.execute(sql, params or [])
    names = [c[0] for c in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def merge(block_dirs: list[Path], out: Path, sources: Path = DATA / "sources", gdw: Path = GDW) -> dict:
    started = time.perf_counter()
    con = model.connect()
    out.mkdir(parents=True, exist_ok=True)
    found = [d for d in block_dirs if (d / "dams.parquet").exists()]
    files = lambda name: "[" + ", ".join(f"'{d / name}'" for d in found) + "]"  # noqa: E731
    blocks = read_rows(con, f"SELECT * FROM read_parquet({files('dams.parquet')})")
    dams = merge_blocks(blocks)
    matches = resolve_matches(read_rows(con, f"SELECT * FROM read_parquet({files('matches.parquet')})"))

    # countries, by the dam's point
    con.execute("CREATE TEMP TABLE pts AS SELECT unnest(?::VARCHAR[]) AS dam_id, unnest(?::DOUBLE[]) AS lon, "
                "unnest(?::DOUBLE[]) AS lat", [list(dams), [d["lon"] for d in dams.values()], [d["lat"] for d in dams.values()]])
    iso3 = dict(con.execute(f"""
        SELECT p.dam_id, any_value(c.iso3) FROM pts p JOIN read_parquet('{sources / 'countries.parquet'}') c
          ON ST_Contains(c.geometry, ST_Point(p.lon, p.lat)) GROUP BY 1""").fetchall())

    # South Africa's register, by name inside South Africa
    za_rows = read_rows(con, f"SELECT * FROM read_parquet('{sources / 'register_za.parquet'}')")
    gdw_rows = {f"gdw:{r['GDW_ID']}": r for r in read_rows(con, f"""
        SELECT GDW_ID, DAM_NAME, RES_NAME, ALT_NAME, RIVER, YEAR_DAM, PRE_YEAR, DAM_HGT_M, CAP_MCM, POWER_MW, MAIN_USE, URL
        FROM read_parquet('{gdw}')""")}
    def gdw_names(g) -> set[str]:
        return {n.strip() for n in [g["DAM_NAME"], g["RES_NAME"], *(g["ALT_NAME"] or "").split(";")] if n and n.strip()}

    targets = [{"dam_id": k, "names": {match.norm(n) for n in d["names"] | gdw_names(gdw_rows.get(k) or {
                    "DAM_NAME": None, "RES_NAME": None, "ALT_NAME": None})} - {""}}
               for k, d in dams.items() if iso3.get(k) == "ZAF"]
    rivers = {k: match.river_norm(g["RIVER"]) for k, g in gdw_rows.items() if g["RIVER"] and iso3.get(k) == "ZAF"}
    za_found, za_ambiguous, za_unmatched = match.za_by_name(
        [{"no": i, "name": r["name"], "river": r["river"]} for i, r in enumerate(za_rows)], targets, rivers)
    matches["register_za"] = {dam_id: {"key": i, "tier": how} for i, dam_id, how in za_found}

    # the matched source rows
    values: dict[str, dict] = {"register_za": dict(enumerate(za_rows))}
    for source in ("register_us", "register_no", "wikidata"):
        keys = sorted({m["key"] for m in matches.get(source, {}).values()})
        values[source] = {r["key"]: r for r in read_rows(
            con, f"SELECT * FROM read_parquet('{sources / f'{source}.parquet'}') WHERE key IN (SELECT unnest(?::VARCHAR[]))",
            [keys])} if keys else {}

    rows, index = [], []
    for dam_id, d in dams.items():
        g = gdw_rows.get(dam_id) if dam_id.startswith("gdw:") else None
        got = {s: values[s][m["key"]] for s, per in matches.items() if (m := per.get(dam_id)) and m["key"] in values[s]}
        offered = {  # each source's values in the dams columns
            **{s: {"name": tidy(r["name"]), "river": tidy(r["river"]), "height_m": r["height_m"],
                   "capacity_mcm": r["capacity_mcm"], "main_use": tidy(r["purpose"]), "owner": tidy(r["owner"]),
                   "operator": tidy(r["operator"]), "wikipedia": r["article"],
                   "year": built(r["year"]), "url": r["url"]} for s, r in got.items()},
            "osm": {"name": d["osm_name"], "operator": d["osm_operator"], "year": built(d["osm_year"]),
                    "url": osm_url(d["osm_year_id"])},
        }
        if g:
            offered["gdw"] = {"name": g["DAM_NAME"] or g["RES_NAME"], "river": g["RIVER"], "height_m": positive(g["DAM_HGT_M"]),
                              "capacity_mcm": positive(g["CAP_MCM"]), "power_mw": positive(g["POWER_MW"]),
                              "main_use": g["MAIN_USE"], "year": built(g["YEAR_DAM"]), "url": g["URL"] or None}
        since = source = url = before = None
        for s in YEAR_ORDER:
            if offered.get(s, {}).get("year"):
                since, source, url = offered[s]["year"], s, offered[s].get("url")
                break
        if since is None and g and built(g["PRE_YEAR"]):
            before, source, url = built(g["PRE_YEAR"]), "gdw", g["URL"] or None
        row = {"dam_id": dam_id, "since": since, "before_year": before, "year_source": SOURCE_IDS.get(source),
               "year_url": url, "barrier": d["barrier"], "iso3": iso3.get(dam_id)}
        for field, order in FIELD_ORDER.items():
            row[field] = next((offered[s][field] for s in order if offered.get(s, {}).get(field) not in (None, "")), None)
        names = set(d["names"]) | {offered[s]["name"] for s in offered if offered[s].get("name")}
        if g:
            names |= gdw_names(g)
        seen = {(row["name"] or "").casefold()}
        row["other_names"] = []
        for n in sorted(names, key=str.casefold):
            if n.casefold() not in seen:
                seen.add(n.casefold())
                row["other_names"].append(n)
        named = bool(row["name"] or since or before or g)
        if named:
            rows.append({c: row[c] for c in ROW_COLUMNS})
        index.append({"dam_id": dam_id, "lon": d["lon"], "lat": d["lat"], "point_max_zoom": d["point_max_zoom"],
                      "area_km2": d["area_km2"], "since": since, "barrier": d["barrier"], "named": named})

    write(con, out / "dams.parquet", rows, ROW_TYPES)
    write(con, out / "index.parquet", index, INDEX_TYPES)
    by_source = {SOURCE_IDS[s]: sum(1 for r in rows if r["year_source"] == SOURCE_IDS[s] and r["since"]) for s in YEAR_ORDER}
    summary = {
        "blocks": len(found), "dams": len(dams), "rows": len(rows),
        "dams_in_2plus_blocks": sum(1 for d in dams.values() if d["blocks"] > 1),
        "barrier": {k: sum(1 for i in index if i["barrier"] == k) for k in ("full", "partial", "offstream", "unknown")},
        "since": sum(1 for r in rows if r["since"]), "before_year": sum(1 for r in rows if r["before_year"]),
        "since_by_source": by_source,
        "since_after_2016": sum(1 for r in rows if r["since"] and r["since"] > 2016),
        "matched": {s: len(per) for s, per in matches.items()},
        "register_za": {"ambiguous": za_ambiguous, "unmatched": za_unmatched},
        "fields": {f: sum(1 for r in rows if r[f]) for f in (*FIELD_ORDER, "iso3")},
        "point_max_zoom": {str(z): sum(1 for i in index if i["point_max_zoom"] == z) for z in range(9, model.MAX_ZOOM + 1)},
        "dams_parquet_bytes": (out / "dams.parquet").stat().st_size,
        "seconds": round(time.perf_counter() - started, 1),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    return summary


ROW_TYPES = {
    "dam_id": "VARCHAR", "name": "VARCHAR", "other_names": "VARCHAR[]", "river": "VARCHAR", "iso3": "VARCHAR",
    "since": "INTEGER", "before_year": "INTEGER", "year_source": "VARCHAR", "year_url": "VARCHAR", "barrier": "VARCHAR",
    "height_m": "DOUBLE", "capacity_mcm": "DOUBLE", "power_mw": "DOUBLE", "main_use": "VARCHAR", "operator": "VARCHAR",
    "owner": "VARCHAR", "wikipedia": "VARCHAR",
}
INDEX_TYPES = {"dam_id": "VARCHAR", "lon": "DOUBLE", "lat": "DOUBLE", "point_max_zoom": "INTEGER", "area_km2": "DOUBLE",
               "since": "INTEGER", "barrier": "VARCHAR", "named": "BOOLEAN"}


def write(con, dest: Path, rows: list[dict], types: dict[str, str]) -> None:
    import records  # dams/records.py

    records.write_rows(con, dest, rows, types)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("blocks", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(merge(args.blocks, args.out), indent=1))


if __name__ == "__main__":
    main()
