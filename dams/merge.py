#!/usr/bin/env python3
"""Join the block records (dams/records.py) into one record per dam, with its year from the first source that has one,
the card values, and its country. Task 02 of Dam Years.

  python dams/merge.py data/dams/records/kruger data/dams/records/orange --out data/dams/merged/windows

Reads, besides the block folders: the Global Dam Watch seed (data/water/gdw-seed/barriers.parquet) and the prepared
sources and countries (data/dams/sources/, dams/sources.py prepare). Writes to --out:
  dams.parquet     the rows of the Supabase `dams` table: every dam with a name, a year or Global Dam Watch data
  index.parquet    every dam: dam_id, point, point_max_zoom, area_km2, since, barrier, named; the tiles read it
  summary.json     the counts

The rules (cookbook/recipes/dam-records-v2.yaml):
- A dam in two blocks is one: its counts and area are summed, and the better point is kept (a reservoir's over a
  wall's over the Global Dam Watch point, then the larger).
- A register dam with a position goes to one dam within 1 km: by a shared name, then the closer size, then the nearer
  wall (choose_registers). A pair whose sizes clearly disagree is refused and gives nothing.
- A Wikidata item belongs to one dam: its wall's tag, else the nearest that shares its name, else the nearest. Other
  dams keep it only as parts that touch the first, without its height and capacity (choose_items).
- South Africa's register (no positions) matches by name among the dams inside South Africa (match.za_by_name).
- Values checked by hand (cookbook/dam-values.csv) beat every source.
- The year is the first of YEAR_ORDER; with none, a Global Dam Watch "built before" year goes to before_year.
- A card value is the first source that has one, in the order of FIELD_ORDER.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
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
    "gdw": "global-dam-watch", "osm": "openstreetmap", "wikidata": "wikidata", "hand": "nature-watch-checked",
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
# Global Dam Watch holds many former names in South Africa, such as Hendrik Verwoerd for Gariep. Chosen by the user on
# 16 December 2026; elsewhere OpenStreetMap often names a part of the dam, or writes another script.
COUNTRY_NAME_ORDER = {"ZAF": ("osm", "gdw", *REGISTERS, "wikidata")}
OSM_TYPES = {"n": "node", "w": "way", "r": "relation"}
MAX_HEIGHT_M = 336.0  # Rogun, 335 m, is the tallest dam under construction
MAX_DEPTH_M = 300.0  # capacity over reservoir area; past it the two are not of the same reservoir
MIN_DEPTH_M = 0.05
SIZE_TIMES = {"named": 20.0, "near": 4.0}  # a register dam's size may differ from Global Dam Watch's by this factor
WALL_TIMES = 3.0  # walls this far apart in height are not the same wall, such as a dam and its side wall
MIN_WALL_M = 5.0  # below it a Global Dam Watch height is too rough to judge by
ZA_TIMES = 10.0  # the same for South Africa's register, matched by name
VALUE_TIMES = 3.0  # a Wikidata height or capacity further than this from Global Dam Watch's is dropped
HAND_VALUES = HERE.parent / "cookbook" / "dam-values.csv"  # checked by hand, before every source
GENERIC_NAMES = {
    "dam", "dams", "dam wall", "farm dam", "reservoir", "reservoirs", "pond", "weir", "lake", "barrage", "presa", "represa",
    "embalse", "barragem", "açude", "damm", "stausee", "unknown", "unnamed", "no name", "n/a", "none", "سد", "水库", "水坝",
    "spillway", "水池", "水庫", "大坝", "ダム", "댐", "저수지", "บ่อ", "göl", "gölet", "baraj",
}
NO_VALUE = {"unknown", "unk", "n/a", "na", "none", "not available", "not known", "private", "-"}
INITIALS = {"US", "USA", "USDA", "USACE", "USBR", "USFS", "USFWS", "FS", "FWS", "BLM", "BIA", "BOR", "DOI", "NPS", "NRCS", "TVA",
            "LLC", "LLP", "LP", "PUD", "HOA", "DNR", "DNRC", "DOT", "II", "III", "IV", "VI", "VII", "VIII"}
SMALL_WORDS = {"and", "of", "the", "for", "in", "on", "at", "de", "del", "la", "van", "der", "og"}
ROW_COLUMNS = ("dam_id", "name", "other_names", "river", "iso3", "since", "before_year", "year_source", "year_url",
               "barrier", "height_m", "capacity_mcm", "power_mw", "main_use", "operator", "owner", "wikipedia")


def tidy(text) -> str | None:
    """Trimmed text, with an all-capitals register value in title case; None when empty."""
    if text is None:
        return None
    text = " ".join(str(text).split())
    if not text:
        return None
    if text.casefold() in NO_VALUE:
        return None
    if not text.isupper() or len(text) <= 3:
        return text

    def word(m) -> str:
        w = m.group(0)
        if w in INITIALS:
            return w
        if m.start() and w.lower() in SMALL_WORDS:
            return w.lower()
        if w[1:2] in ("'", "’"):  # O'Brien
            return w[:3] + w[3:].lower()
        return w[0] + w[1:].lower()

    return re.sub(r"[^\W\d_]+(?:['’][^\W\d_]+)?", word, text)


def proper_name(text) -> str | None:
    """A dam's name, None when it is only a generic word such as Dam."""
    text = tidy(text)
    return None if text is None or text.casefold() in GENERIC_NAMES else text


def web_link(url) -> str | None:
    """A whole web address, None for text, spaces and a National Inventory page without its dam id."""
    url = (url or "").strip()
    return url if re.match(r"https?://\S+$", url) and "/system//" not in url else None


def times(a: float | None, b: float | None) -> float | None:
    """How many times one size is the other, at least 1; None when either is missing."""
    return max(a / b, b / a) if a and b and a > 0 and b > 0 else None


def size_gap(row: dict, g: dict | None, area_km2: float | None) -> float | None:
    """How many times a register row's size differs from the dam's: against the Global Dam Watch capacity, else its
    height; without either, infinite when the capacity cannot fit the reservoir's area, else None (nothing to compare)."""
    if g:
        gap = times(row["capacity_mcm"], positive(g["CAP_MCM"])) or times(row["height_m"], positive(g["DAM_HGT_M"]))
        if gap:
            return gap
    if area_km2 and row["capacity_mcm"]:
        depth = row["capacity_mcm"] / area_km2
        if depth > MAX_DEPTH_M or (area_km2 > 1 and depth < MIN_DEPTH_M):
            return math.inf
    return None


def choose_registers(candidates: list[dict], values: dict[str, dict], dams: dict[str, dict], names: dict[str, set[str]],
                     gdw_rows: dict[str, dict]) -> tuple[dict[str, dict], dict[str, int]]:
    """One register dam per dam: ({dam_id: match}, counts of what was refused). A register dam goes to one dam, and to
    others nearby only when they share its name.

    A pair is refused when the sizes disagree by SIZE_TIMES, or when the names differ, no wall or point is near and no
    size confirms it. A low side wall of a tall dam is refused too. The rest are taken in order: a shared name, the closer
    size, the taller wall of the same name, the nearer wall, the nearer shape."""
    pairs, refused = [], {"size": 0, "side_wall": 0, "outline_only": 0}
    for m in candidates:
        row, d = values.get(m["key"]), dams.get(m["dam_id"])
        if row is None or d is None:
            continue
        row_names = {match.norm(n) for n in [row["name"], *(row["names"] or [])]} - {""}
        named = match.any_names_match(row_names, names[m["dam_id"]])
        gap = size_gap(row, gdw_rows.get(m["dam_id"]), d["area_km2"])
        if gap is not None and gap > SIZE_TIMES["named" if named else "near"]:
            refused["size"] += 1
            continue
        tall = positive(gdw_rows[m["dam_id"]]["DAM_HGT_M"]) if m["dam_id"] in gdw_rows else None
        height = positive(row["height_m"])
        if tall and tall >= MIN_WALL_M and (times(tall, height) or 1) > WALL_TIMES:
            refused["side_wall"] += 1
            continue
        if not named and m["anchor_km"] is None and gap is None and names[m["dam_id"]] and row_names:
            refused["outline_only"] += 1
            continue
        # side walls share the dam's name and capacity, so the tallest of several named rows is the dam
        order = (not named, round(math.log10(gap)) if gap else 0, -(height or 0.0) if named else 0.0, m["anchor_km"] is None, m["anchor_km"] or 0.0, m["km"],
                 -(row["capacity_mcm"] or 0.0), m["key"], m["dam_id"])
        pairs.append((order, m | {"tier": "name" if named else "near"}))
    out, used = {}, set()
    for _, m in sorted(pairs, key=lambda p: p[0]):
        if m["dam_id"] not in out and m["key"] not in used:
            out[m["dam_id"]] = m
            used.add(m["key"])
    # A pond and its wall that do not touch are two dams here. Both take the register dam whose name they share.
    for order, m in sorted(pairs, key=lambda p: p[0]):
        if order[0] or m["dam_id"] in out:
            continue
        row = values[m["key"]]
        row_names = {match.norm(n) for n in [row["name"], *(row["names"] or [])]} - {""}
        if any(match.names_match(a, b) and match.numbers(a) == match.numbers(b) for a in row_names for b in names[m["dam_id"]]):
            out[m["dam_id"]] = m
    return out, refused


def choose_items(matches: list[dict], dams: dict[str, dict]) -> dict[str, dict]:
    """{dam_id: match} for Wikidata. An item is its first dam's by match.item_order; another dam keeps it only as a part
    of that one. A dam keeps its best item."""
    by_key: dict[str, dict[str, dict]] = {}
    for m in matches:
        per = by_key.setdefault(m["key"], {})
        if m["dam_id"] not in per or (m["km"], m["part_of"] is None) < (per[m["dam_id"]]["km"], per[m["dam_id"]]["part_of"] is None):
            per[m["dam_id"]] = m
    out: dict[str, dict] = {}
    for per in by_key.values():
        order = lambda m: match.item_order(m, (dams.get(m["dam_id"]) or {}).get("area_km2"))  # noqa: E731
        first = min(per.values(), key=order)
        for m in per.values():
            if m is not first and m["part_of"] != first["dam_id"]:
                continue
            m = m | {"part": m is not first}
            prev = out.get(m["dam_id"])
            if prev is None or (m["part"], match.TIER_RANK[m["tier"]], m["km"]) < (prev["part"], match.TIER_RANK[prev["tier"]], prev["km"]):
                out[m["dam_id"]] = m
    return out


def hand_values(path: Path) -> dict[str, dict[str, dict]]:
    """{dam_id: {field: {value, source_url}}} from the hand-checked file."""
    out: dict[str, dict[str, dict]] = {}
    if path.exists():
        with path.open(newline="") as handle:
            for r in csv.DictReader(handle):
                if r["field"] not in ("since", "barrier"):
                    raise SystemExit(f"{path.name}: {r['field']} is not a field this file may set")
                out.setdefault(r["dam_id"], {})[r["field"]] = r
    return out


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


def read_rows(con, sql: str, params=None) -> list[dict]:
    cur = con.execute(sql, params or [])
    names = [c[0] for c in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def merge(block_dirs: list[Path], out: Path, sources: Path = DATA / "sources", gdw: Path = GDW,
          hand: Path = HAND_VALUES) -> dict:
    started = time.perf_counter()
    con = model.connect()
    out.mkdir(parents=True, exist_ok=True)
    found = [d for d in block_dirs if (d / "dams.parquet").exists()]
    files = lambda name: "[" + ", ".join(f"'{d / name}'" for d in found) + "]"  # noqa: E731
    blocks = read_rows(con, f"SELECT * FROM read_parquet({files('dams.parquet')})")
    dams = merge_blocks(blocks)
    candidates = read_rows(con, f"SELECT * FROM read_parquet({files('matches.parquet')})")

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
        [{"no": i, "name": r["name"], "river": r["river"], "capacity_mcm": r["capacity_mcm"]} for i, r in enumerate(za_rows)],
        targets, rivers, {k: size for k, g in gdw_rows.items() if (size := positive(g["CAP_MCM"]))})
    # a side wall registered under the dam's name gives no year and no detail
    za_kept = [(i, dam_id, how) for i, dam_id, how in za_found
               if (size_gap(za_rows[i], gdw_rows.get(dam_id), dams[dam_id]["area_km2"]) or 1) <= ZA_TIMES]
    matches: dict[str, dict[str, dict]] = {"register_za": {dam_id: {"key": i, "tier": how} for i, dam_id, how in za_kept}}
    refused = {"register_za": {"size": len(za_found) - len(za_kept)}}

    # the matched source rows
    values: dict[str, dict] = {"register_za": dict(enumerate(za_rows))}
    for source in ("register_us", "register_no", "wikidata"):
        keys = sorted({m["key"] for m in candidates if m["source"] == source})
        values[source] = {r["key"]: r for r in read_rows(
            con, f"SELECT * FROM read_parquet('{sources / f'{source}.parquet'}') WHERE key IN (SELECT unnest(?::VARCHAR[]))",
            [keys])} if keys else {}

    near = {m["dam_id"] for m in candidates if m["source"] in ("register_us", "register_no")}
    names_of = {k: {match.norm(n) for n in dams[k]["names"] | (gdw_names(gdw_rows[k]) if k in gdw_rows else set())} - {""}
                for k in near if k in dams}
    for source in ("register_us", "register_no"):
        matches[source], refused[source] = choose_registers(
            [m for m in candidates if m["source"] == source], values[source], dams, names_of, gdw_rows)
    matches["wikidata"] = choose_items([m for m in candidates if m["source"] == "wikidata"], dams)
    checked = hand_values(hand)

    rows, index, dropped = [], [], {"height_m": 0, "capacity_mcm": 0}
    for dam_id, d in dams.items():
        g = gdw_rows.get(dam_id) if dam_id.startswith("gdw:") else None
        got = {s: values[s][m["key"]] for s, per in matches.items() if (m := per.get(dam_id)) and m["key"] in values[s]}
        offered = {  # each source's values in the dams columns
            **{s: {"name": proper_name(r["name"]), "river": tidy(r["river"]), "height_m": positive(r["height_m"]),
                   "capacity_mcm": positive(r["capacity_mcm"]), "main_use": tidy(r["purpose"]), "owner": tidy(r["owner"]),
                   "operator": tidy(r["operator"]), "wikipedia": r["article"],
                   "year": built(r["year"]), "url": web_link(r["url"])} for s, r in got.items()},
            "osm": {"name": proper_name(d["osm_name"]), "operator": tidy(d["osm_operator"]), "year": built(d["osm_year"]),
                    "url": osm_url(d["osm_year_id"])},
        }
        if g:
            offered["gdw"] = {"name": proper_name(g["DAM_NAME"]) or proper_name(g["RES_NAME"]), "river": g["RIVER"], "height_m": positive(g["DAM_HGT_M"]),
                              "capacity_mcm": positive(g["CAP_MCM"]), "power_mw": positive(g["POWER_MW"]),
                              "main_use": g["MAIN_USE"], "year": built(g["YEAR_DAM"]), "url": web_link(g["URL"])}
        item = offered.get("wikidata")
        if item:
            part = matches["wikidata"][dam_id]["part"]
            for field in ("height_m", "capacity_mcm"):  # a part is not the size of the whole; feet are not metres
                if part or (times(item[field], offered.get("gdw", {}).get(field)) or 1) > VALUE_TIMES:
                    item[field] = None
        for values_ in offered.values():
            if (values_.get("height_m") or 0) > MAX_HEIGHT_M:
                values_["height_m"] = None
                dropped["height_m"] += 1
        for s, values_ in offered.items():
            if s != "gdw" and d["area_km2"] and (values_.get("capacity_mcm") or 0) / d["area_km2"] > MAX_DEPTH_M and \
                    not (times(values_["capacity_mcm"], offered.get("gdw", {}).get("capacity_mcm")) or math.inf) <= VALUE_TIMES:
                values_["capacity_mcm"] = None
                dropped["capacity_mcm"] += 1
        since = source = url = before = None
        for s in YEAR_ORDER:
            if offered.get(s, {}).get("year"):
                since, source, url = offered[s]["year"], s, offered[s].get("url")
                break
        if since is None and g and built(g["PRE_YEAR"]):
            before, source, url = built(g["PRE_YEAR"]), "gdw", web_link(g["URL"])
        fixed = checked.get(dam_id, {})
        if "since" in fixed:
            since, before, source, url = int(fixed["since"]["value"]), None, "hand", web_link(fixed["since"]["source_url"])
        if "barrier" in fixed:
            d["barrier"] = fixed["barrier"]["value"]
        row = {"dam_id": dam_id, "since": since, "before_year": before, "year_source": SOURCE_IDS.get(source),
               "year_url": url, "barrier": d["barrier"], "iso3": iso3.get(dam_id)}
        name_order = COUNTRY_NAME_ORDER.get(iso3.get(dam_id), FIELD_ORDER["name"])
        for field, order in (FIELD_ORDER | {"name": name_order}).items():
            row[field] = next((offered[s][field] for s in order if offered.get(s, {}).get(field) not in (None, "")), None)
        names = {n for n in d["names"] if proper_name(n)} | {offered[s]["name"] for s in offered if offered[s].get("name")}
        if g:
            names |= {n for n in gdw_names(g) if proper_name(n)}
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
    by_source = {SOURCE_IDS[s]: sum(1 for r in rows if r["year_source"] == SOURCE_IDS[s] and r["since"]) for s in ("hand", *YEAR_ORDER)}
    missing = sorted(set(checked) - set(dams))
    summary = {
        "blocks": len(found), "dams": len(dams), "rows": len(rows),
        "dams_in_2plus_blocks": sum(1 for d in dams.values() if d["blocks"] > 1),
        "barrier": {k: sum(1 for i in index if i["barrier"] == k) for k in ("full", "partial", "offstream", "unknown")},
        "since": sum(1 for r in rows if r["since"]), "before_year": sum(1 for r in rows if r["before_year"]),
        "since_by_source": by_source,
        "since_after_2016": sum(1 for r in rows if r["since"] and r["since"] > 2016),
        "matched": {s: len(per) for s, per in matches.items()},
        "register_za": {"ambiguous": za_ambiguous, "unmatched": za_unmatched},
        "refused": refused, "dropped": dropped, "hand_values_without_a_dam": missing,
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
