#!/usr/bin/env python3
"""Match the year sources to dams, and count what each adds.

  python dams/match.py wikidata gdw        Wikidata against every Global Dam Watch dam, worldwide
  python dams/match.py wikidata kruger     Wikidata against the dam model of a window, or za (dams/model.py)
  python dams/match.py register-za za      South Africa's register against the za dam model
  python dams/match.py register us         a register with positions (us, no) against Global Dam Watch

Rules (MATCH):
  tag     an OpenStreetMap wall whose `wikidata` tag names the item. Exact.
  name    the item lies within NAME_KM of one of the dam's shapes, and a name of the item matches a name of the dam
          after the generic words (dam, reservoir, barrage, presa ...) are cut: equal, one inside the other, or a
          similarity of at least NAME_RATIO. The nearest such item wins.
  near    the item lies within NEAR_KM of the dam's wall or point, the dam has no name, and no other dam is nearer.
A Wikidata year is the official opening (P1619), else the service entry (P729), else the inception (P571).
"""
from __future__ import annotations

import argparse
import csv
import difflib
import json
import math
import re
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).parent
DATA = HERE.parent / "data" / "dams"
WATER = HERE.parent / "data" / "water"
NAME_KM = 5.0
NEAR_KM = 0.5
NAME_RATIO = 0.85
KM_PER_DEG = 111.32
GENERIC = {
    "dam", "dams", "barrage", "barragem", "barrages", "presa", "represa", "embalse", "reservoir", "reservoirs",
    "reservatorio", "reservatório", "lake", "lac", "lago", "see", "stausee", "talsperre", "weir", "wehr", "the", "of",
    "de", "del", "la", "le", "do", "da", "das", "dos", "di", "pond", "tank", "sperre", "stuwmeer", "stuwdam", "barrage",
    "diga", "invaso", "baraj", "barajı", "göleti", "gölü", "vodokhranilishche", "vodokhranilishe", "reservoar",
    "magasin", "nádrž", "zbiornik", "jezioro", "suidam", "damm", "hydroelectric", "power", "station", "plant", "hpp",
    "hydro", "scheme", "project", "no", "and", "en", "y", "e", "et",
}


def norm(name: str | None) -> str:
    """A name without accents, punctuation, case and generic words."""
    if not name:
        return ""
    text = unicodedata.normalize("NFKD", name)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    words = [w for w in re.split(r"[^\w]+", text) if w and w not in GENERIC]
    return " ".join(words)


def numbers(name: str) -> set[int]:
    """The numbers in a name: Quapaw Creek Site-07 is site 7."""
    return {int(n) for n in re.findall(r"\d+", name)}


def names_match(a: str, b: str) -> bool:
    """Two normalised names match: equal, one a whole-word part of the other, or similar. Names numbered apart, such as
    site 7 and site 8, do not."""
    if not a or not b or (numbers(a) and numbers(b) and numbers(a) != numbers(b)):
        return False
    if a == b:
        return True
    wa, wb = set(a.split()), set(b.split())
    if wa <= wb or wb <= wa:
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= NAME_RATIO


def any_names_match(xs: set[str], ys: set[str]) -> bool:
    return any(names_match(x, y) for x in xs for y in ys)


def number(value: str | None) -> float | None:
    """A Wikidata quantity, or None for an unknown value (a blank node) or bad text."""
    try:
        return float(value) if value else None
    except ValueError:
        return None


def year_of(value: str | None) -> int | None:
    """The year of a Wikidata time such as 1967-01-01T00:00:00Z, or None for BCE and bad values."""
    if not value or value.startswith("-"):
        return None
    m = re.match(r"(\d{3,4})-", value)
    return int(m.group(1)) if m else None


def km(a, b) -> float:
    """The distance between two lon/lat shapes in km, scaled at their latitude."""
    return a.distance(b) * KM_PER_DEG * max(math.cos(math.radians((a.centroid.y + b.centroid.y) / 2)), 0.2)


def load_wikidata():
    """Items with their point, names (all labels and aliases) and values."""
    from shapely import wkt

    items, names = {}, {}
    with (DATA / "wikidata" / "names.csv").open() as handle:
        for row in csv.DictReader(handle):
            names.setdefault(row["item"].rsplit("/", 1)[-1], set()).add(norm(row["name"]))
    with (DATA / "wikidata" / "items.csv").open() as handle:
        for row in csv.DictReader(handle):
            qid = row["item"].rsplit("/", 1)[-1]
            try:
                point = wkt.loads(row["coord"])
            except Exception:
                continue
            opening, service, inception = year_of(row["opening"]), year_of(row["service"]), year_of(row["inception"])
            year = opening or service or inception
            items[qid] = {
                "qid": qid, "point": point, "label": row["label"], "names": (names.get(qid, set()) | {norm(row["label"])}) - {""},
                "year": year, "year_from": "P1619" if opening else "P729" if service else "P571" if inception else None,
                "height_m": number(row["height"]),
                "volume_m3": number(row["volume"]),
                "operator": row["operator"] or None, "owner": row["owner"] or None, "river": row["river"] or None,
                "use": row["use"] or None, "article": row["article"] or None,
                "kind": "reservoir" if row["kind"].endswith("Q131681") else "dam",
            }
    return items


def match_targets(targets: list[dict], items: dict, tags: dict[str, str]) -> list[dict]:
    """The best Wikidata item for each target. A target has dam_id, names (normalised), shapes (shapely) and
    anchors (the wall or point shapes, for `near`)."""
    from shapely import STRtree

    qids = list(items)
    tree = STRtree([items[q]["point"] for q in qids])
    pad = NAME_KM / KM_PER_DEG / 0.2  # a wide box, the exact distance is checked
    out = []
    near_best: dict[str, tuple[float, str]] = {}
    for t in targets:
        if t["dam_id"] in tags and tags[t["dam_id"]] in items:
            out.append({"dam_id": t["dam_id"], "qid": tags[t["dam_id"]], "tier": "tag", "km": 0.0})
            continue
        best = None
        for shape in t["shapes"]:
            west, south, east, north = shape.bounds
            from shapely.geometry import box

            for i in tree.query(box(west - pad, south - pad, east + pad, north + pad)):
                item = items[qids[i]]
                d = km(shape, item["point"])
                if d <= NAME_KM and any_names_match(t["names"], item["names"]) and (best is None or d < best[0]):
                    best = (d, item["qid"])
        if best:
            out.append({"dam_id": t["dam_id"], "qid": best[1], "tier": "name", "km": round(best[0], 3)})
            continue
        if not t["names"]:
            for shape in t["anchors"]:
                for i in tree.query(shape.buffer(NEAR_KM / KM_PER_DEG / 0.2)):
                    item = items[qids[i]]
                    d = km(shape, item["point"])
                    if d <= NEAR_KM and (best is None or d < best[0]):
                        best = (d, item["qid"])
            if best:
                prev = near_best.get(best[1])
                if prev is None or best[0] < prev[0]:
                    near_best[best[1]] = (best[0], t["dam_id"])
    for qid, (d, dam_id) in near_best.items():  # an item matched by position goes to its nearest unnamed dam only
        out.append({"dam_id": dam_id, "qid": qid, "tier": "near", "km": round(d, 3)})
    return out


def con_spatial():
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    return con


def gdw_targets(con) -> list[dict]:
    """Every Global Dam Watch dam: its point and reservoir as shapes, the point as anchor, and its names."""
    from shapely import wkb

    res = {gid: wkb.loads(bytes(g)) for gid, g in con.execute(
        f"SELECT GDW_ID, ST_AsWKB(geometry) FROM read_parquet('{WATER / 'gdw-seed' / 'reservoirs.parquet'}')").fetchall()}
    out = []
    for gid, dam, resn, alt, g in con.execute(
            f"SELECT GDW_ID, DAM_NAME, RES_NAME, ALT_NAME, ST_AsWKB(geometry) FROM read_parquet('{WATER / 'gdw-seed' / 'barriers.parquet'}')").fetchall():
        point = wkb.loads(bytes(g))
        names = {norm(n) for n in (dam, resn, *(alt or "").split(";"))} - {""}
        out.append({"dam_id": f"gdw:{gid}", "names": names, "shapes": [point] + ([res[gid]] if gid in res else []),
                    "anchors": [point]})
    return out


def area_targets(con, name: str) -> tuple[list[dict], dict[str, str]]:
    """The dams of the model, with every name their shapes carry and the Wikidata tags of their walls."""
    from shapely import wkb

    shapes = DATA / "model" / f"shapes-{name}.parquet"
    targets: dict[str, dict] = {}
    for dam_id, role, n1, n2, n3, osm_id, g in con.execute(
            f"SELECT dam_id, role, name, alt_name, reservoir, osm_id, ST_AsWKB(geometry) FROM read_parquet('{shapes}')").fetchall():
        t = targets.setdefault(dam_id, {"dam_id": dam_id, "names": set(), "shapes": [], "anchors": [], "osm_walls": set()})
        t["names"] |= {norm(n) for n in (n1, n2, n3)} - {""}
        geom = wkb.loads(bytes(g))
        t["shapes"].append(geom)
        if role != "reservoir":
            t["anchors"].append(geom)
        if role == "wall" and osm_id:
            t["osm_walls"].add(osm_id)
    infra = [WATER / "infra" / f"{name}.parquet"] if name != "za" else sorted((DATA / "seed" / "infra").glob("*.parquet"))
    files = "[" + ", ".join(f"'{p}'" for p in infra) + "]"
    wall_tag = dict(con.execute(f"SELECT osm_id, wikidata FROM read_parquet({files}) WHERE wikidata IS NOT NULL").fetchall())
    tags = {}
    for t in targets.values():
        for osm_id in t["osm_walls"]:
            if osm_id in wall_tag:
                tags[t["dam_id"]] = wall_tag[osm_id]
    return list(targets.values()), tags


def known_years(con, name: str) -> dict[str, dict]:
    """The years the dams already have: Global Dam Watch YEAR_DAM or PRE_YEAR, and OpenStreetMap start_date."""
    b = WATER / "gdw-seed" / "barriers.parquet"
    out = {f"gdw:{gid}": {"gdw_year": y if y and y > 0 else None, "gdw_pre_year": p if p and p > 0 else None}
           for gid, y, p in con.execute(f"SELECT GDW_ID, YEAR_DAM, PRE_YEAR FROM read_parquet('{b}')").fetchall()}
    if name != "gdw":
        for dam_id, start in con.execute(
                f"SELECT dam_id, min(start_date) FROM read_parquet('{DATA / 'model' / f'shapes-{name}.parquet'}') "
                f"WHERE start_date IS NOT NULL GROUP BY 1").fetchall():
            m = re.search(r"(1[6-9]\d\d|20[0-2]\d)", start or "")
            if m:
                out.setdefault(dam_id, {})["osm_year"] = int(m.group(1))
    return out


def wikidata(name: str) -> dict:
    con = con_spatial()
    items = load_wikidata()
    if name == "gdw":
        targets, tags = gdw_targets(con), {}
    else:
        targets, tags = area_targets(con, name)
    matches = match_targets(targets, items, tags)
    known = known_years(con, name)
    rows = []
    for m in matches:
        item = items[m["qid"]]
        k = known.get(m["dam_id"], {})
        rows.append({**m, **{key: item[key] for key in ("year", "year_from", "height_m", "volume_m3", "operator", "owner",
                                                        "river", "use", "article", "label")},
                     "gdw_year": k.get("gdw_year"), "gdw_pre_year": k.get("gdw_pre_year"), "osm_year": k.get("osm_year")})
    out = DATA / "match"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"wikidata-{name}.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    has_year = lambda r: r["gdw_year"] or r["osm_year"]  # noqa: E731
    dated = [r for r in rows if r["year"]]
    both = [r for r in dated if r["gdw_year"]]
    result = {
        "area": name, "dams": len(targets), "matched": len(rows),
        "by_tier": {t: sum(1 for r in rows if r["tier"] == t) for t in ("tag", "name", "near")},
        "matched_with_year": len(dated),
        "years_gained": sum(1 for r in dated if not has_year(r)),
        "years_gained_by_tier": {t: sum(1 for r in dated if not has_year(r) and r["tier"] == t) for t in ("tag", "name", "near")},
        "years_gained_where_gdw_pre_year": sum(1 for r in dated if not has_year(r) and r["gdw_pre_year"]),
        "agree_with_gdw": {"both": len(both), "same_year": sum(1 for r in both if r["year"] == r["gdw_year"]),
                           "within_2": sum(1 for r in both if abs(r["year"] - r["gdw_year"]) <= 2)},
        "fills": {key: sum(1 for r in rows if r[key]) for key in ("height_m", "volume_m3", "operator", "owner", "river", "use", "article")},
    }
    (out / f"wikidata-{name}-summary.json").write_text(json.dumps(result, indent=1))
    return result


def coord_template(text: str):
    """(lon, lat) from a {{coord|d|m|s|S|d|m|s|E}} or {{coord|lat|lon}} template, or None."""
    m = re.search(r"\{\{coord\|([^}]*)\}\}", text, re.I)
    if not m:
        return None
    parts = [p.strip() for p in m.group(1).split("|") if "=" not in p]
    nums, dirs, values = [], [], []
    for p in parts:
        if p.upper() in ("N", "S", "E", "W"):
            dirs.append(p.upper())
            values.append(nums)
            nums = []
        else:
            try:
                nums.append(float(p))
            except ValueError:
                pass
    if len(values) == 2:
        lat = sum(v / 60 ** i for i, v in enumerate(values[0])) * (-1 if dirs[0] == "S" else 1)
        lon = sum(v / 60 ** i for i, v in enumerate(values[1])) * (-1 if dirs[1] == "W" else 1)
        return lon, lat
    if len(nums) >= 2:
        return nums[1], nums[0]
    return None


def wiki_link(cell: str) -> tuple[str, str | None]:
    """The shown name and the linked page of a cell's first [[link]], else its plain text."""
    m = re.search(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", cell)
    if m:
        return (m.group(2) or m.group(1)).strip(), m.group(1).strip()
    return re.sub(r"<[^>]+>|\{\{[^}]*\}\}|'{2,3}", "", cell).strip(), None


def wikipedia_rows(key: str) -> list[dict]:
    """The rows of a list page's tables: name, page, year (the first 4-digit year in the year column), height and
    coordinate. Only the South Africa list has tables with these columns."""
    text = (DATA / "wikipedia" / f"{key}.wikitext").read_text()
    text = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", text, flags=re.S)
    rows = []
    for table in re.findall(r"\{\|.*?\n\|\}", text, flags=re.S):
        blocks = table.split("\n|-")
        header = [h.strip().lower() for h in re.findall(r"^!(.*)$", "\n".join(blocks[:2]), re.M)]

        def col(word):
            return next((i for i, h in enumerate(header) if word in h), None)

        year_col, height_col = col("year"), col("height")
        for block in blocks[1:]:
            cells = [c[1:].strip() for c in re.findall(r"^\|(?![-}]).*$", block, re.M)]
            if not cells or year_col is None or len(cells) <= year_col:
                continue
            name, page = wiki_link(cells[0])
            year = re.search(r"\b(1[6-9]\d\d|20[0-2]\d)\b", cells[year_col])
            height = None
            if height_col is not None and len(cells) > height_col:
                h = re.search(r"\d+(?:\.\d+)?", cells[height_col].replace(",", ""))
                height = float(h.group(0)) if h else None
            rows.append({"name": name, "page": page, "year": int(year.group(1)) if year else None, "height_m": height,
                         "coord": coord_template(block)})
    return rows


def wikipedia(name: str) -> dict:
    """The South Africa list against the za dam model, by name within NAME_KM of its coordinate, and what it adds
    beyond Wikidata (run dams/match.py wikidata za first)."""
    from shapely.geometry import Point

    con = con_spatial()
    rows = wikipedia_rows(name)
    targets, _ = area_targets(con, name)
    known = known_years(con, name)
    wd = {}
    for line in (DATA / "match" / f"wikidata-{name}.jsonl").read_text().splitlines():
        r = json.loads(line)
        wd[r["dam_id"]] = r
    items = {f"wp{i}": {"qid": f"wp{i}", "point": Point(*r["coord"]), "names": {norm(r["name"])} - {""}, **r}
             for i, r in enumerate(rows) if r["coord"]}
    matches = [m for m in match_targets(targets, items, {}) if m["tier"] == "name"]
    out_rows, gained, beyond = [], 0, 0
    for m in matches:
        r = items[m["qid"]]
        k = known.get(m["dam_id"], {})
        has = k.get("gdw_year") or k.get("osm_year")
        new = bool(r["year"] and not has)
        gained += new
        beyond += bool(new and not wd.get(m["dam_id"], {}).get("year"))
        out_rows.append({"dam_id": m["dam_id"], "name": r["name"], "page": r["page"], "year": r["year"],
                         "height_m": r["height_m"], "km": m["km"], "gdw_year": k.get("gdw_year"),
                         "wikidata_year": wd.get(m["dam_id"], {}).get("year")})
    (DATA / "match" / f"wikipedia-{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in out_rows))
    both = [r for r in out_rows if r["year"] and r["gdw_year"]]
    result = {"area": name, "list_rows": len(rows), "rows_with_year": sum(1 for r in rows if r["year"]),
              "rows_with_coord": len(items), "matched": len(out_rows), "years_gained": gained,
              "years_gained_beyond_wikidata": beyond,
              "agree_with_gdw": {"both": len(both), "same_year": sum(1 for r in both if r["year"] == r["gdw_year"]),
                                 "within_2": sum(1 for r in both if abs(r["year"] - r["gdw_year"]) <= 2)},
              "heights": sum(1 for r in out_rows if r["height_m"])}
    (DATA / "match" / f"wikipedia-{name}-summary.json").write_text(json.dumps(result, indent=1))
    return result


REGISTER_ZA = DATA / "registers" / "za" / "List of Registered Dams Jul2025.xlsx"
ZA_BOUNDARY = HERE.parent / "data" / "seed" / "cropland-2024" / "boundary.geojson"  # geoBoundaries ADM0 ZAF
RIVER_WORDS = {"river", "rivier", "riv", "spruit", "stream", "loop", "tributary", "trib", "of", "a", "the"}


def river_norm(name: str | None) -> str:
    return " ".join(w for w in norm(name).split() if w not in RIVER_WORDS)


def za_by_name(register: list[dict], targets: list[dict], rivers: dict[str, str],
               sizes: dict[str, float] | None = None) -> tuple[list[tuple], int, int]:
    """South Africa's register rows ({no, name, river}) to dams ({dam_id, names} with normalised names) inside South
    Africa, by name: a name that fits one dam and one row matches. Where it fits several, the register's river against
    the Global Dam Watch river (`rivers`, river_norm'd) decides, else the row is ambiguous. A dam takes one row.
    Rows may carry `capacity_mcm`, and `sizes` a dam's Global Dam Watch capacity: of several rows that fit one dam (the
    main wall and its side walls), the one nearest that capacity is kept, else the largest.
    Returns ([(no, dam_id, how)], ambiguous, unmatched)."""
    by_name: dict[str, list[str]] = {}
    for t in targets:
        for n in t["names"]:
            by_name.setdefault(n, []).append(t["dam_id"])
    row_count: dict[str, int] = {}
    for r in register:
        row_count[norm(r["name"])] = row_count.get(norm(r["name"]), 0) + 1
    ambiguous = unmatched = 0
    fits: dict[str, list[tuple[dict, str]]] = {}
    for r in register:
        key = norm(r["name"])
        candidates = sorted(set(by_name.get(key, [])))
        if not key or not candidates:
            unmatched += 1
            continue
        how = "name"
        if len(candidates) > 1 or row_count[key] > 1:
            by_river = [c for c in candidates if rivers.get(c) and rivers[c] == river_norm(r["river"])]
            if len(by_river) != 1:
                ambiguous += 1
                continue
            candidates, how = by_river, "name+river"
        fits.setdefault(candidates[0], []).append((r, how))
    out = []
    for dam_id, rows in fits.items():
        size = (sizes or {}).get(dam_id)

        def order(entry) -> tuple:
            capacity = entry[0].get("capacity_mcm") or 0.0
            return (abs(math.log10(capacity / size)) if size and capacity else math.inf if size else 0.0), -capacity

        row, how = min(rows, key=order)  # the first of equals, as in the register
        ambiguous += len(rows) - 1
        out.append((row["no"], dam_id, how))
    return out, ambiguous, unmatched


def register_za(name: str) -> dict:
    """South Africa's List of Registered Dams (no coordinates) against the za dam model inside South Africa, by name.

    A register name matches the dams whose names are equal after norm(). Where one name fits several dams, or several
    rows, the river decides: the register's river against the Global Dam Watch river of the dam. Otherwise the row is
    left out as ambiguous. Dams outside South Africa's boundary are not candidates.
    """
    from shapely import prepared
    from shapely.geometry import Point, shape

    con = con_spatial()
    con.execute("INSTALL excel; LOAD excel")
    rows = con.execute(f"""
        SELECT "No of dam", "Name of dam", "Completion date", "River or Watercourse", "Dam type", "Wall height (m)",
               "Capacity (1000 cub m)", "Purpose", "Owner Group", "Province"
        FROM read_xlsx('{REGISTER_ZA}', all_varchar = true)""").fetchall()
    border = prepared.prep(shape(json.loads(ZA_BOUNDARY.read_text())["features"][0]["geometry"]))
    inside = {d for d, lon, lat in con.execute(
        f"SELECT dam_id, lon, lat FROM read_parquet('{DATA / 'model' / f'dams-{name}.parquet'}')").fetchall()
        if border.contains(Point(lon, lat))}
    targets, _ = area_targets(con, name)
    targets = [t for t in targets if t["dam_id"] in inside]
    rivers = {f"gdw:{gid}": river_norm(r) for gid, r in con.execute(
        f"SELECT GDW_ID, RIVER FROM read_parquet('{WATER / 'gdw-seed' / 'barriers.parquet'}') WHERE COUNTRY = 'South Africa'").fetchall()}
    known = known_years(con, name)
    register = [{"no": i, "name": r[1], "river": r[3]} for i, r in enumerate(rows)]  # 3 register numbers repeat
    found, ambiguous, unmatched = za_by_name(register, targets, rivers)
    out = []
    for i, dam_id, how in found:
        no, dam_name, done, river, kind, height, capacity, purpose, owner, province = rows[i]
        year = re.search(r"(1[6-9]\d\d|20[0-2]\d)", done or "")
        k = known.get(dam_id, {})
        out.append({"dam_id": dam_id, "register_no": no, "name": dam_name, "how": how,
                    "year": int(year.group(1)) if year else None, "river": river, "dam_type": kind,
                    "height_m": number(height), "capacity_mcm": (number(capacity) or 0) / 1000 or None,
                    "purpose": purpose, "owner_group": owner, "province": province,
                    "gdw_year": k.get("gdw_year"), "osm_year": k.get("osm_year")})
    (DATA / "match" / f"register-za-{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in out))
    wd = {}
    for line in (DATA / "match" / f"wikidata-{name}.jsonl").read_text().splitlines():
        r = json.loads(line)
        wd[r["dam_id"]] = r
    has = lambda r: r["gdw_year"] or r["osm_year"]  # noqa: E731
    gained = [r for r in out if r["year"] and not has(r)]
    both = [r for r in out if r["year"] and r["gdw_year"]]
    result = {
        "area": name, "register_rows": len(rows), "rows_with_year": sum(1 for r in rows if r[2]),
        "dams_in_za": len(targets), "named_dams_in_za": sum(1 for t in targets if t["names"]),
        "matched": len(out), "by_how": {h: sum(1 for r in out if r["how"] == h) for h in ("name", "name+river")},
        "matched_gdw": sum(1 for r in out if r["dam_id"].startswith("gdw:")),
        "matched_osm": sum(1 for r in out if r["dam_id"].startswith("osm:")),
        "ambiguous": ambiguous, "unmatched": unmatched,
        "years_gained": len(gained),
        "years_gained_beyond_wikidata": sum(1 for r in gained if not wd.get(r["dam_id"], {}).get("year")),
        "years_after_2016": sum(1 for r in out if r["year"] and r["year"] > 2016),
        "agree_with_gdw": {"both": len(both), "same_year": sum(1 for r in both if r["year"] == r["gdw_year"]),
                           "within_2": sum(1 for r in both if abs(r["year"] - r["gdw_year"]) <= 2)},
        "fills": {"height_m": sum(1 for r in out if r["height_m"]), "capacity": sum(1 for r in out if r["capacity_mcm"]),
                  "purpose": sum(1 for r in out if r["purpose"]), "owner_group": sum(1 for r in out if r["owner_group"]),
                  "river": sum(1 for r in out if r["river"])},
    }
    (DATA / "match" / f"register-za-{name}-summary.json").write_text(json.dumps(result, indent=1))
    return result


PART_KM = 0.1  # dams this close share a Wikidata item as parts of one dam
TIER_RANK = {"tag": 0, "name": 1, "near": 2}


def item_order(m: dict, area_km2: float | None) -> tuple:
    """Which of several dams a Wikidata item belongs to: the better tier, then the nearer, then the larger reservoir."""
    return TIER_RANK[m["tier"]], m["km"], -(area_km2 or 0.0), m["dam_id"]


REGISTER_KM = 1.0  # a register dam with a position matches the nearest Global Dam Watch dam of its country within this


def register_rows(code: str) -> tuple[str, list[tuple]]:
    """(Global Dam Watch country, [(id, lat, lon, year)]) for a register with positions, downloaded to data/dams/registers."""
    folder = DATA / "registers" / code
    if code == "us":
        rows = []
        with open(folder / "nid.csv", newline="", encoding="utf-8-sig") as f:
            next(f)  # "Data Last Updated:" line
            for r in csv.DictReader(f):
                lat, lon = number(r["Latitude"]), number(r["Longitude"])
                year = int(number(r["Year Completed"]) or 0) or None
                if lat is not None and lon is not None:
                    rows.append((r["NID ID"], lat, lon, year))
        return "United States", rows
    if code == "no":
        rows = []
        for path in sorted(folder.glob("dams-*.geojson")):
            for feat in json.loads(path.read_text())["features"]:
                lon, lat = feat["geometry"]["coordinates"][:2]
                p = feat["properties"]
                rows.append((str(p["damNr"]), lat, lon, p["idriftsattAar"] or None))
        return "Norway", rows
    raise SystemExit(f"no register {code}")


def register(code: str) -> dict:
    """Match a register with positions to Global Dam Watch: the nearest register dam within REGISTER_KM of each dam."""
    country, rows = register_rows(code)
    con = con_spatial()
    gdw = con.execute(
        f"SELECT GDW_ID, YEAR_DAM, ST_Y(ST_Centroid(geometry)), ST_X(ST_Centroid(geometry)) "
        f"FROM read_parquet('{WATER / 'gdw-seed' / 'barriers.parquet'}') WHERE COUNTRY = ?", [country]).fetchall()
    cell = {}
    for r in rows:
        cell.setdefault((round(r[1], 1), round(r[2], 1)), []).append(r)
    out = []
    for gid, gyear, lat, lon in gdw:
        near = [r for dy in (-0.1, 0, 0.1) for dx in (-0.1, 0, 0.1)
                for r in cell.get((round(lat + dy, 1), round(lon + dx, 1)), [])]
        dist = lambda r: math.hypot(r[1] - lat, (r[2] - lon) * math.cos(math.radians(lat))) * KM_PER_DEG  # noqa: E731
        best = min(near, key=dist, default=None)
        if best and dist(best) <= REGISTER_KM:
            out.append({"dam_id": f"gdw:{gid}", "register_id": best[0], "year": best[3],
                        "gdw_year": gyear if gyear and gyear > 0 else None})
    both = [r for r in out if r["year"] and r["gdw_year"]]
    result = {
        "register": code, "rows": len(rows), "rows_with_year": sum(1 for r in rows if r[3]),
        "rows_after_2016": sum(1 for r in rows if r[3] and r[3] > 2016),
        "gdw_dams": len(gdw), "gdw_dated": sum(1 for g in gdw if g[1] and g[1] > 0),
        "matched_gdw": len(out), "years_gained_on_gdw": sum(1 for r in out if r["year"] and not r["gdw_year"]),
        "agree_with_gdw": {"both": len(both), "same_year": sum(1 for r in both if r["year"] == r["gdw_year"]),
                           "within_2": sum(1 for r in both if abs(r["year"] - r["gdw_year"]) <= 2)},
        "rows_with_year_not_on_gdw": sum(1 for r in rows if r[3]) - sum(1 for r in out if r["year"]),
    }
    (DATA / "match").mkdir(parents=True, exist_ok=True)
    with open(DATA / "match" / f"register-{code}-gdw.jsonl", "w") as f:
        f.writelines(json.dumps(r) + "\n" for r in out)
    (DATA / "match" / f"register-{code}-gdw-summary.json").write_text(json.dumps(result, indent=1))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", choices=("wikidata", "wikipedia", "register-za", "register"))
    parser.add_argument("name")
    args = parser.parse_args()
    run = {"wikidata": wikidata, "wikipedia": wikipedia, "register-za": register_za, "register": register}[args.source]
    print(json.dumps(run(args.name), indent=1))


if __name__ == "__main__":
    sys.exit(main())
