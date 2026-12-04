#!/usr/bin/env python3
"""Count, worldwide, the water polygons, ponds and lakes each reservoir or pond word in the dams recipe would add.

  python water/words.py read     data/water/words/named.parquet: every named row of those kinds in Overture base/water
  python water/words.py count    data/water/words/counts.json: rows, rows no dam touches, bbox area and examples a word

Reads only the id, subtype, class, primary name and bbox columns from Overture's public bucket, so it runs on the
laptop at no charge. The area is the bbox area, an upper bound. A row is "touched" when the v2 water seed holds it
(data/water/seed-v2/, a copy of gs://nature-watch-bucket/seeds/water/overture/2026-10-21.0/v2/).
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import rules  # noqa: E402
import seed  # noqa: E402

OUT = seed.DATA / "words"
NAMED = OUT / "named.parquet"
SEED_V2 = seed.DATA / "seed-v2"
KINDS = rules.TOUCHED_KINDS


def connect():
    import duckdb

    con = duckdb.connect()
    for ext in ("httpfs", "spatial"):
        con.execute(f"INSTALL {ext}; LOAD {ext}")
    con.execute("SET s3_region='us-west-2'")
    return con


def kinds_where() -> str:
    return " OR ".join(f"(subtype = '{s}' AND class = '{c}')" for s, c in KINDS)


def command_read() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    con = connect()
    con.execute(f"""
        COPY (SELECT id, subtype, class, names.primary AS name, bbox FROM read_parquet('{seed.THEMES["water"]}')
              WHERE ({kinds_where()}) AND names.primary IS NOT NULL)
        TO '{NAMED}' (FORMAT parquet, COMPRESSION zstd)
    """)
    rows = con.execute(f"SELECT count(*) FROM '{NAMED}'").fetchone()[0]
    print(json.dumps({"rows": rows, "bytes": NAMED.stat().st_size, "seconds": round(time.perf_counter() - started, 1)}))


def word_list() -> list[tuple[str, str, str]]:
    """(list, word, pattern) for every word and part, each on its own."""
    names = rules._names
    out = [("reservoir_words", w, rules.word_pattern([w])) for w in names["reservoir_words"]]
    out += [("reservoir_parts", p, rules.part_pattern([p])) for p in names["reservoir_parts"]]
    out += [("pond_words", w, rules.word_pattern([w])) for w in names["pond_words"]]
    return out


def command_count() -> None:
    con = connect()
    area = (f"(bbox.xmax - bbox.xmin) * (bbox.ymax - bbox.ymin) * {rules.KM_PER_DEG} * {rules.KM_PER_DEG} "
            "* cos(radians((bbox.ymin + bbox.ymax) / 2))")
    con.execute(f"CREATE TABLE n AS SELECT *, {area} AS km2 FROM '{NAMED}'")
    con.execute(f"CREATE TABLE touched AS SELECT DISTINCT id FROM read_parquet('{SEED_V2}/*.parquet')")
    con.execute("CREATE TABLE n2 AS SELECT n.*, t.id IS NOT NULL AS touched FROM n LEFT JOIN touched t USING (id)")
    result = {"named_rows": con.execute("SELECT count(*) FROM n2").fetchone()[0], "words": []}
    for kind, word, pattern in word_list():
        cap = f" AND km2 <= {rules.POND_MAX_KM2}" if kind == "pond_words" else ""
        rows, untouched, km2, km2_new, over = con.execute(f"""
            SELECT count(*), count(*) FILTER (WHERE NOT touched), round(sum(km2)),
                   round(sum(km2) FILTER (WHERE NOT touched)), count(*) FILTER (WHERE km2 > {rules.POND_MAX_KM2})
            FROM n2 WHERE regexp_matches({rules.kept_name()}, ?){cap}""", [pattern]).fetchone()
        examples = [r[0] for r in con.execute(f"""
            SELECT name FROM n2 WHERE regexp_matches({rules.kept_name()}, ?){cap} AND NOT touched
            ORDER BY hash(id) LIMIT 8""", [pattern]).fetchall()]
        largest = con.execute(f"""
            SELECT name, round(km2) FROM n2 WHERE regexp_matches({rules.kept_name()}, ?){cap} AND NOT touched
            ORDER BY km2 DESC LIMIT 3""", [pattern]).fetchall()
        result["words"].append({"list": kind, "word": word, "rows": rows, "untouched": untouched, "bbox_km2": km2,
                                "untouched_bbox_km2": km2_new, "over_cap": over, "examples": examples,
                                "largest": largest})
    every = f"({rules.reservoir_named()} OR ({rules.pond_named()} AND km2 <= {rules.POND_MAX_KM2}))"
    result["all"] = dict(zip(("rows", "untouched", "untouched_bbox_km2"), con.execute(
        f"SELECT count(*), count(*) FILTER (WHERE NOT touched), round(sum(km2) FILTER (WHERE NOT touched)) "
        f"FROM n2 WHERE {every}").fetchone()))
    (OUT / "counts.json").write_text(json.dumps(result, ensure_ascii=False, indent=1))
    for w in sorted(result["words"], key=lambda w: -w["untouched"]):
        print(f"{w['list'][:9]:9} {w['word']:16} {w['rows']:>8} {w['untouched']:>8} {w['untouched_bbox_km2'] or 0:>10} "
              f"{w['largest'][:1]} {w['examples'][:4]}")
    print(json.dumps(result["all"]))


def main() -> None:
    {"read": command_read, "count": command_count}[sys.argv[1]]()


if __name__ == "__main__":
    main()
