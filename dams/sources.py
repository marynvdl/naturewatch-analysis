#!/usr/bin/env python3
"""Download the free year sources once, to data/dams/. Each is read by dams/match.py.

  python dams/sources.py wikidata       every Wikidata dam and reservoir with coordinates, from the QLever mirror
  python dams/sources.py wikipedia      the dam lists of South Africa and Laos on English Wikipedia
  python dams/sources.py prepare        each year source as one Parquet file of the same columns, and the countries,
                                        in data/dams/sources/ (task 02)
  python dams/sources.py prepare --upload    and copy them to SOURCES_PATH, which the records job reads

South Africa's List of Registered Dams is downloaded by hand into data/dams/registers/za/: the Department of Water and
Sanitation site refuses automated requests (HTTP 403). The US National Inventory of Dams and Norway's NVE dams were
downloaded to data/dams/registers/{us,no}/ in task 01, and Natural Earth's countries to data/dams/countries/ in task 02.

The release, licence and row counts are in dams/README.md.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import time
import urllib.parse
import urllib.request
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
DATA = HERE.parent / "data" / "dams"
AGENT = {"User-Agent": "dam-years-sample/0.1 (research script)"}
QLEVER = "https://qlever.dev/api/wikidata"

# Instances of dam (Q12323) or reservoir (Q131681) or their subclasses, with a coordinate. One row per item: the
# earliest inception (P571), official opening (P1619) and service entry (P729), and the other values joined by "|".
WIKIDATA_QUERY = """
PREFIX wd: <http://www.wikidata.org/entity/>
PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX schema: <http://schema.org/>
SELECT ?item (SAMPLE(?c) AS ?coord) (SAMPLE(?k) AS ?kind) (SAMPLE(?l) AS ?label)
       (MIN(?inc) AS ?inception) (MIN(?opn) AS ?opening) (MIN(?svc) AS ?service)
       (SAMPLE(?h) AS ?height) (SAMPLE(?v) AS ?volume)
       (GROUP_CONCAT(DISTINCT ?operatorLabel; SEPARATOR="|") AS ?operator)
       (GROUP_CONCAT(DISTINCT ?ownerLabel; SEPARATOR="|") AS ?owner)
       (GROUP_CONCAT(DISTINCT ?riverLabel; SEPARATOR="|") AS ?river)
       (GROUP_CONCAT(DISTINCT ?useLabel; SEPARATOR="|") AS ?use)
       (SAMPLE(?a) AS ?article)
WHERE {
  VALUES ?k { wd:Q12323 wd:Q131681 }
  ?item wdt:P31/wdt:P279* ?k ; wdt:P625 ?c .
  OPTIONAL { ?item rdfs:label ?l . FILTER (LANG(?l) = "en") }
  OPTIONAL { ?item wdt:P571 ?inc }
  OPTIONAL { ?item wdt:P1619 ?opn }
  OPTIONAL { ?item wdt:P729 ?svc }
  OPTIONAL { ?item wdt:P2048 ?h }
  OPTIONAL { ?item wdt:P2234 ?v }
  OPTIONAL { ?item wdt:P137 ?operator_ . ?operator_ rdfs:label ?operatorLabel . FILTER (LANG(?operatorLabel) = "en") }
  OPTIONAL { ?item wdt:P127 ?owner_ . ?owner_ rdfs:label ?ownerLabel . FILTER (LANG(?ownerLabel) = "en") }
  OPTIONAL { ?item wdt:P177 ?river_ . ?river_ rdfs:label ?riverLabel . FILTER (LANG(?riverLabel) = "en") }
  OPTIONAL { ?item wdt:P366 ?use_ . ?use_ rdfs:label ?useLabel . FILTER (LANG(?useLabel) = "en") }
  OPTIONAL { ?a schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> }
}
GROUP BY ?item
"""

# Labels in other languages, for the name match: every label and alias of the same items, one row per name.
WIKIDATA_NAMES = """
PREFIX wd: <http://www.wikidata.org/entity/>
PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
SELECT DISTINCT ?item ?name WHERE {
  VALUES ?kind { wd:Q12323 wd:Q131681 }
  ?item wdt:P31/wdt:P279* ?kind ; wdt:P625 ?coord .
  { ?item rdfs:label ?name } UNION { ?item skos:altLabel ?name }
}
"""


def sparql_csv(query: str) -> str:
    body = urllib.parse.urlencode({"query": query}).encode()
    request = urllib.request.Request(QLEVER, data=body, headers={**AGENT, "Accept": "text/csv"})
    with urllib.request.urlopen(request, timeout=600) as response:
        return response.read().decode()


def wikidata() -> dict:
    started = time.perf_counter()
    out = DATA / "wikidata"
    out.mkdir(parents=True, exist_ok=True)
    items = sparql_csv(WIKIDATA_QUERY)
    (out / "items.csv").write_text(items)
    names = sparql_csv(WIKIDATA_NAMES)
    (out / "names.csv").write_text(names)
    record = {"items": sum(1 for _ in csv.reader(io.StringIO(items))) - 1,
              "names": sum(1 for _ in csv.reader(io.StringIO(names))) - 1,
              "bytes": (out / "items.csv").stat().st_size + (out / "names.csv").stat().st_size,
              "fetched": time.strftime("%Y-%m-%d"), "endpoint": QLEVER,
              "wall_seconds": round(time.perf_counter() - started, 1)}
    (out / "record.json").write_text(json.dumps(record, indent=1))
    return record


WIKIPEDIA_PAGES = {"za": "List_of_dams_in_South_Africa", "laos": "Dams_and_reservoirs_in_Laos"}


def wikipedia() -> dict:
    """The wikitext of each list page, as fetched, with its revision id."""
    out = DATA / "wikipedia"
    out.mkdir(parents=True, exist_ok=True)
    record = {}
    for key, page in WIKIPEDIA_PAGES.items():
        url = ("https://en.wikipedia.org/w/api.php?action=parse&prop=wikitext|revid&format=json&formatversion=2"
               f"&redirects=1&page={page}")
        with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=60) as response:
            data = json.loads(response.read())["parse"]
        (out / f"{key}.wikitext").write_text(data["wikitext"])
        record[key] = {"page": data["title"], "revid": data["revid"], "bytes": len(data["wikitext"].encode()),
                       "fetched": time.strftime("%Y-%m-%d")}
    (out / "record.json").write_text(json.dumps(record, indent=1))
    return record


SOURCES_PATH = "gs://nature-watch-bucket/seeds/dams/sources/"
PREPARED = DATA / "sources"
COUNTRIES_ZIP = DATA / "countries" / "ne_10m_admin_0_countries.zip"
FT_M = 0.3048
ACRE_FT_MCM = 1233.48184 / 1e6
# One row per source record. `names` holds every name and alias, for the name match; `year` the build year.
COLUMNS = ("key", "lon", "lat", "year", "year_from", "name", "names", "river", "owner", "operator", "purpose",
           "height_m", "capacity_mcm", "article", "url")


def _first(text: str | None) -> str | None:
    """The first of a "|"-joined Wikidata list, or None."""
    return (text or "").split("|")[0].strip() or None


def _year(value) -> int | None:
    import re

    m = re.search(r"(1[6-9]\d\d|20[0-2]\d)", str(value or ""))
    return int(m.group(1)) if m else None


def _number(value) -> float | None:
    try:
        return float(str(value).replace(",", "")) if value not in (None, "") else None
    except ValueError:
        return None


def prepared_rows(source: str) -> list[dict]:
    """The rows of one source in COLUMNS. Positions are WGS 84 lon/lat; South Africa's register has none."""
    from match import year_of  # dams/match.py

    rows: list[dict] = []
    if source == "wikidata":
        names: dict[str, list[str]] = {}
        with (DATA / "wikidata" / "names.csv").open() as handle:
            for r in csv.DictReader(handle):
                names.setdefault(r["item"].rsplit("/", 1)[-1], []).append(r["name"])
        with (DATA / "wikidata" / "items.csv").open() as handle:
            for r in csv.DictReader(handle):
                qid = r["item"].rsplit("/", 1)[-1]
                coord = r["coord"].removeprefix("POINT(").removesuffix(")").split()
                if len(coord) != 2:
                    continue
                opening, service, inception = year_of(r["opening"]), year_of(r["service"]), year_of(r["inception"])
                volume = _number(r["volume"])
                rows.append({
                    "key": qid, "lon": float(coord[0]), "lat": float(coord[1]),
                    "year": opening or service or inception,
                    "year_from": "P1619" if opening else "P729" if service else "P571" if inception else None,
                    "name": r["label"] or None, "names": sorted(set(names.get(qid, [])) | ({r["label"]} - {""})),
                    "river": _first(r["river"]), "owner": _first(r["owner"]), "operator": _first(r["operator"]),
                    "purpose": _first(r["use"]), "height_m": _number(r["height"]),
                    "capacity_mcm": volume / 1e6 if volume else None, "article": r["article"] or None,
                    "url": f"https://www.wikidata.org/wiki/{qid}",
                })
    elif source == "register_us":
        with open(DATA / "registers" / "us" / "nid.csv", newline="", encoding="utf-8-sig") as handle:
            next(handle)  # "Data Last Updated:" line
            for r in csv.DictReader(handle):
                lat, lon = _number(r["Latitude"]), _number(r["Longitude"])
                if lat is None or lon is None:
                    continue
                height, storage = _number(r["NID Height (Ft)"]), _number(r["NID Storage (Acre-Ft)"])
                year = int(_number(r["Year Completed"]) or 0) or None
                rows.append({
                    "key": r["NID ID"], "lon": lon, "lat": lat, "year": year, "year_from": "Year Completed" if year else None,
                    "name": r["Dam Name"] or None,
                    "names": sorted({n.strip() for f in ("Dam Name", "Other Names", "Former Names")
                                     for n in (r[f] or "").split(";") if n.strip()}),
                    "river": r["River or Stream Name"] or None, "owner": r["Owner Names"] or None, "operator": None,
                    "purpose": r["Primary Purpose"] or None, "height_m": height * FT_M if height else None,
                    "capacity_mcm": storage * ACRE_FT_MCM if storage else None, "article": None,
                    "url": f"https://nid.sec.usace.army.mil/#/dams/system/{r['NID ID']}/summary",
                })
    elif source == "register_no":
        for path in sorted((DATA / "registers" / "no").glob("dams-*.geojson")):
            for feat in json.loads(path.read_text())["features"]:
                lon, lat = feat["geometry"]["coordinates"][:2]
                p = feat["properties"]
                rows.append({
                    "key": str(p["damNr"]), "lon": lon, "lat": lat, "year": p["idriftsattAar"] or None,
                    "year_from": "idriftsattAar" if p["idriftsattAar"] else None,
                    "name": p["damNavn"] or None, "names": [p["damNavn"]] if p["damNavn"] else [],
                    "river": None, "owner": p["damAnsvarlig"] or None, "operator": None,
                    "purpose": p["damFormal_Liste"] or None, "height_m": None,
                    "capacity_mcm": p["volumOppdemt_Mm3"] or None, "article": None, "url": None,
                })
    elif source == "register_za":
        import duckdb

        from match import REGISTER_ZA

        con = duckdb.connect()
        con.execute("INSTALL excel; LOAD excel")
        for no, name, done, river, height, capacity, purpose in con.execute(f"""
                SELECT "No of dam", "Name of dam", "Completion date", "River or Watercourse", "Wall height (m)",
                       "Capacity (1000 cub m)", Purpose
                FROM read_xlsx('{REGISTER_ZA}', all_varchar = true)""").fetchall():
            capacity = _number(capacity)
            purpose = (purpose or "").strip()
            rows.append({
                "key": no, "lon": None, "lat": None, "year": _year(done), "year_from": "Completion date" if _year(done) else None,
                "name": (name or "").strip() or None, "names": [name.strip()] if name and name.strip() else [],
                "river": (river or "").strip() or None, "owner": None, "operator": None,
                "purpose": purpose.capitalize() if purpose and purpose != "INFORMATION NOT AVAILABLE" else None,
                "height_m": _number(height), "capacity_mcm": capacity / 1000 if capacity else None,
                "article": None, "url": None,
            })
    else:
        raise SystemExit(f"no source {source}")
    return rows


PREPARED_SOURCES = ("wikidata", "register_us", "register_no", "register_za")


def prepare(upload: bool) -> dict:
    """Write each source in COLUMNS, and the countries with their ISO 3166 code, to data/dams/sources/."""
    import duckdb

    PREPARED.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial")
    record = {}
    for source in PREPARED_SOURCES:
        rows = prepared_rows(source)
        lines = PREPARED / f"{source}.jsonl"
        lines.write_text("".join(json.dumps({c: r[c] for c in COLUMNS}) + "\n" for r in rows))
        dest = PREPARED / f"{source}.parquet"
        con.execute(f"""COPY (SELECT key::VARCHAR AS key, lon::DOUBLE AS lon, lat::DOUBLE AS lat, year::INTEGER AS year,
                               year_from::VARCHAR AS year_from, name::VARCHAR AS name, names::VARCHAR[] AS names,
                               river::VARCHAR AS river, owner::VARCHAR AS owner, operator::VARCHAR AS operator,
                               purpose::VARCHAR AS purpose, height_m::DOUBLE AS height_m,
                               capacity_mcm::DOUBLE AS capacity_mcm, article::VARCHAR AS article, url::VARCHAR AS url
                        FROM read_json('{lines}', format = 'newline_delimited', columns = {{
                            key: 'VARCHAR', lon: 'DOUBLE', lat: 'DOUBLE', year: 'INTEGER', year_from: 'VARCHAR',
                            name: 'VARCHAR', names: 'VARCHAR[]', river: 'VARCHAR', owner: 'VARCHAR',
                            operator: 'VARCHAR', purpose: 'VARCHAR', height_m: 'DOUBLE', capacity_mcm: 'DOUBLE',
                            article: 'VARCHAR', url: 'VARCHAR'}}))
                        TO '{dest}' (FORMAT parquet, COMPRESSION zstd)""")
        lines.unlink()
        record[source] = {"rows": len(rows), "with_year": sum(1 for r in rows if r["year"]),
                          "with_position": sum(1 for r in rows if r["lon"] is not None), "bytes": dest.stat().st_size}
    countries = PREPARED / "countries.parquet"
    con.execute(f"""COPY (SELECT CASE WHEN ISO_A3_EH <> '-99' THEN ISO_A3_EH END AS iso3, NAME AS country, geom AS geometry
                          FROM ST_Read('/vsizip/{COUNTRIES_ZIP}/ne_10m_admin_0_countries.shp'))
                    TO '{countries}' (FORMAT parquet, COMPRESSION zstd)""")
    record["countries"] = {"rows": con.execute(f"SELECT count(*) FROM '{countries}'").fetchone()[0],
                           "bytes": countries.stat().st_size, "release": "Natural Earth 1:10m Admin 0 Countries 5.1.1"}
    (PREPARED / "record.json").write_text(json.dumps(record, indent=1))
    if upload:
        import subprocess

        for path in sorted(PREPARED.iterdir()):
            subprocess.run(["gcloud", "storage", "cp", str(path), SOURCES_PATH + path.name], check=True)
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", choices=("wikidata", "wikipedia", "prepare"))
    parser.add_argument("--upload", action="store_true", help="with prepare, copy the files to SOURCES_PATH")
    args = parser.parse_args()
    if args.source == "prepare":
        print(json.dumps(prepare(args.upload)))
        return
    print(json.dumps({"wikidata": wikidata, "wikipedia": wikipedia}[args.source]()))


if __name__ == "__main__":
    main()
