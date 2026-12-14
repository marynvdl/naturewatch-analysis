#!/usr/bin/env python3
"""Download the free year sources once, to data/dams/. Each is read by dams/match.py.

  python dams/sources.py wikidata       every Wikidata dam and reservoir with coordinates, from the QLever mirror
  python dams/sources.py wikipedia      the dam lists of South Africa and Laos on English Wikipedia

South Africa's List of Registered Dams is downloaded by hand into data/dams/registers/za/: the Department of Water and
Sanitation site refuses automated requests (HTTP 403).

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
from pathlib import Path

HERE = Path(__file__).parent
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", choices=("wikidata", "wikipedia"))
    args = parser.parse_args()
    print(json.dumps({"wikidata": wikidata, "wikipedia": wikipedia}[args.source]()))


if __name__ == "__main__":
    main()
