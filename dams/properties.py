#!/usr/bin/env python3
"""How often each source fills a card field that Global Dam Watch and OpenStreetMap leave empty, for the user to
choose the card properties. Reads the match outputs of dams/match.py.

  python dams/properties.py      data/dams/match/properties.json
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).parent
DATA = HERE.parent / "data" / "dams"
WATER = HERE.parent / "data" / "water"


def main() -> None:
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial")
    gdw = f"read_parquet('{WATER / 'gdw-seed' / 'barriers.parquet'}')"
    result = {}
    # Wikidata against Global Dam Watch, worldwide: a gap is a field Global Dam Watch leaves empty (-99 or '').
    m = f"read_json('{DATA / 'match' / 'wikidata-gdw.jsonl'}')"
    result["wikidata_vs_gdw"] = dict(zip(
        ["matched", "name", "height_m", "capacity", "operator", "owner", "river", "use", "article"],
        con.execute(f"""
            SELECT count(*),
                   count(*) FILTER (WHERE m.label IS NOT NULL AND b.DAM_NAME = '' AND b.RES_NAME = ''),
                   count(*) FILTER (WHERE m.height_m IS NOT NULL AND b.DAM_HGT_M <= 0),
                   count(*) FILTER (WHERE m.volume_m3 IS NOT NULL AND b.CAP_MCM <= 0),
                   count(*) FILTER (WHERE m.operator IS NOT NULL),
                   count(*) FILTER (WHERE m.owner IS NOT NULL),
                   count(*) FILTER (WHERE m.river IS NOT NULL AND b.RIVER = ''),
                   count(*) FILTER (WHERE m.use IS NOT NULL AND b.MAIN_USE = ''),
                   count(*) FILTER (WHERE m.article IS NOT NULL)
            FROM {m} m JOIN {gdw} b ON 'gdw:' || b.GDW_ID = m.dam_id""").fetchone()))
    # In South Africa's blocks, OpenStreetMap dams have only a name and sometimes an operator: every other field is a gap.
    s = f"read_json('{DATA / 'match' / 'wikidata-za.jsonl'}')"
    result["wikidata_za_osm_dams"] = dict(zip(
        ["matched", "year", "height_m", "capacity", "operator", "owner", "river", "article"],
        con.execute(f"""SELECT count(*), count(year), count(height_m), count(volume_m3), count(operator), count(owner),
                               count(river), count(article) FROM {s} WHERE dam_id LIKE 'osm:%'""").fetchone()))
    w = DATA / "match" / "wikipedia-za.jsonl"
    if w.exists():
        result["wikipedia_za"] = dict(zip(["matched", "height_m", "height_gap_filled"], con.execute(f"""
            SELECT count(*), count(w.height_m), count(*) FILTER (WHERE w.height_m IS NOT NULL AND (b.DAM_HGT_M IS NULL OR b.DAM_HGT_M <= 0))
            FROM read_json('{w}') w LEFT JOIN {gdw} b ON 'gdw:' || b.GDW_ID = w.dam_id""").fetchone()))
    # What the card has today: Global Dam Watch fields filled, worldwide.
    result["gdw_filled"] = dict(zip(
        ["dams", "dam_or_res_name", "height_m", "capacity", "power_mw", "main_use", "river"],
        con.execute(f"""SELECT count(*), count(*) FILTER (WHERE DAM_NAME <> '' OR RES_NAME <> ''),
                               count(*) FILTER (WHERE DAM_HGT_M > 0), count(*) FILTER (WHERE CAP_MCM > 0),
                               count(*) FILTER (WHERE POWER_MW > 0), count(*) FILTER (WHERE MAIN_USE <> ''),
                               count(*) FILTER (WHERE RIVER <> '') FROM {gdw}""").fetchone()))
    (DATA / "match" / "properties.json").write_text(json.dumps(result, indent=1))
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
