#!/usr/bin/env python3
"""Read Overture rail segments in a box, and count what they hold.

  python railways/seed.py box gauteng      every rail segment in a box: data/railways/raw/<name>.parquet
  python railways/seed.py all              every box in railways/boxes.yaml
  python railways/seed.py schema           segments and km by class and by rail flag, and filled names and ids, per box
  python railways/seed.py count            kept rail rows per 10° block: only the subtype and class columns, and the footers
  python railways/seed.py seed             the window seeds from the raw reads: data/railways/seed/<name>.parquet

Only the row groups whose bbox meets the box are read from Overture's public bucket.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "roads"))

import seed as roads_seed  # noqa: E402
import rules  # noqa: E402

DATA = ROOT / "data" / "railways"
BOXES = HERE / "boxes.yaml"
SOURCE = rules.RECIPE["source"]


def load_boxes() -> dict[str, dict]:
    import yaml

    return {b["name"]: b for b in yaml.safe_load(BOXES.read_text())["boxes"]}


def raw_path(name: str) -> Path:
    return DATA / "raw" / f"{name}.parquet"


def bbox_where(bounds) -> str:
    west, south, east, north = bounds
    return f"bbox.xmin <= {east} AND bbox.xmax >= {west} AND bbox.ymin <= {north} AND bbox.ymax >= {south}"


FLAG_VALUES = "flatten(list_transform(coalesce(rail_flags, []), lambda f: f.\"values\"))"

# A seed row: the kept rail segments (rules.status), with their flags as Overture gives them, so the status and the
# tunnel cut can be redone without reading Overture. The OpenStreetMap id is the first way, without its version.
SEED_SELECT = f"""
    SELECT id, class, rail_flags, names.primary AS name,
           split_part(list_filter(coalesce(sources, []), lambda s: s.dataset = 'OpenStreetMap')[1].record_id, '@', 1) AS osm_id,
           bbox, geometry
"""
SEED_WHERE = (
    f"subtype = '{rules.RAIL['subtype']}' AND (class IN ({roads_seed.quoted(rules.MAIN_LINE)}) OR (class = 'unknown' AND "
    f"list_has_any({FLAG_VALUES}, [{roads_seed.quoted(sorted(rules.UNKNOWN_KEPT_WITH))}])))"
)


def seed_path(name: str) -> Path:
    return DATA / "seed" / f"{name}.parquet"


def write_seed(name: str) -> dict:
    """The window seed, from the raw read. The global seed runs the same SELECT on Overture."""
    con = roads_seed.connect()
    dest = seed_path(name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    con.execute(
        f"COPY ({SEED_SELECT} FROM read_parquet('{raw_path(name)}') WHERE {SEED_WHERE} ORDER BY class, id) "
        f"TO '{dest}' (FORMAT parquet, COMPRESSION zstd)"
    )
    record = {"box": name, "rows": con.execute(f"SELECT count(*) FROM read_parquet('{dest}')").fetchone()[0],
              "bytes": dest.stat().st_size, "raw_bytes": raw_path(name).stat().st_size,
              "wall_seconds": round(time.perf_counter() - started, 1)}
    print(json.dumps(record))
    return record


def block_query(source: str, block_bounds) -> str:
    """The global seed rows of one 10° block: every kept rail row whose bbox centre is in it, as roads."""
    centre, order = roads_seed.centre_filter(block_bounds)
    return f"""
        {SEED_SELECT} FROM {source}
        WHERE {bbox_where(block_bounds)} AND {centre} AND {SEED_WHERE}
        ORDER BY {order}
    """


COUNTED_FLAGS = ("is_abandoned", "is_disused", "is_under_construction", "is_tunnel")


def write_block(con, source: str, block_bounds, dest: Path) -> dict:
    """One block's seed at dest, its rows by class, and the rows carrying each status or tunnel flag on any part.
    No file when there is no row."""
    started = time.perf_counter()
    dest.parent.mkdir(parents=True, exist_ok=True)
    con.execute(f"COPY ({block_query(source, block_bounds)}) TO '{dest}' (FORMAT parquet, COMPRESSION zstd)")
    seconds = time.perf_counter() - started
    src = f"read_parquet('{dest}')"
    by_class = dict(con.execute(f"SELECT class, count(*) FROM {src} GROUP BY 1 ORDER BY 1").fetchall())
    by_flag = dict(zip(COUNTED_FLAGS, con.execute(
        "SELECT " + ", ".join(f"count(*) FILTER (WHERE list_contains({FLAG_VALUES}, '{f}'))" for f in COUNTED_FLAGS) + f" FROM {src}"
    ).fetchone()))
    rows = int(sum(by_class.values()))
    stored = dest.stat().st_size
    if rows == 0:
        dest.unlink()
        stored = 0
    return {"rows": rows, "bytes": stored, "seconds": round(seconds, 1),
            "by_class": {k: int(v) for k, v in by_class.items()}, "by_flag": {k: int(v) for k, v in by_flag.items() if v}}


def connect():
    con = roads_seed.connect()
    con.execute(f"SET s3_region='{SOURCE['s3_region']}'")
    return con


def write_box(name: str, box: dict, force: bool = False) -> dict:
    dest = raw_path(name)
    if dest.exists() and not force:
        return {"box": name, "skipped": True}
    dest.parent.mkdir(parents=True, exist_ok=True)
    con = connect()
    started = time.perf_counter()
    con.execute(
        f"COPY (SELECT * FROM read_parquet('{SOURCE['path']}') WHERE subtype = 'rail' AND {bbox_where(box['bounds'])} "
        f"ORDER BY class, id) TO '{dest}' (FORMAT parquet, COMPRESSION zstd)"
    )
    rows = con.execute(f"SELECT count(*) FROM read_parquet('{dest}')").fetchone()[0]
    record = {
        "box": name,
        "rows": rows,
        "bytes": dest.stat().st_size,
        "wall_seconds": round(time.perf_counter() - started, 1),
        "peak_memory_bytes": roads_seed.peak_memory_bytes(),
    }
    print(json.dumps(record))
    return record


def schema(names: list[str]) -> None:
    """data/railways/schema-classes.csv, schema-flags.csv and schema-filled.csv, clipped to each box.

    A flag counts the km of the part of the segment it covers (`between`), or all of it without `between`.
    """
    con = roads_seed.connect()
    boxes = load_boxes()
    classes, flags, filled = [], [], []
    for name in names:
        path = raw_path(name)
        if not path.exists():
            continue
        west, south, east, north = boxes[name]["bounds"]
        km = f"ST_Length_Spheroid(ST_Intersection(geometry, ST_MakeEnvelope({west}, {south}, {east}, {north}))) / 1000"
        src = f"(SELECT *, {km} AS km FROM read_parquet('{path}'))"
        for row in con.execute(
            f"SELECT class, coalesce(subclass, ''), count(*), round(sum(km), 1) FROM {src} GROUP BY ALL ORDER BY 1, 2"
        ).fetchall():
            classes.append({"box": name, "class": row[0], "subclass": row[1], "segments": row[2], "km": row[3]})
        for row in con.execute(
            f"""
            SELECT class, flag, count(DISTINCT id), round(sum(km * share), 1) FROM (
                SELECT id, class, km, unnest(f."values") AS flag,
                       CASE WHEN f."between" IS NULL THEN 1.0 ELSE f."between"[2] - f."between"[1] END AS share
                FROM (SELECT id, class, km, unnest(rail_flags) AS f FROM {src})
            ) GROUP BY ALL ORDER BY 1, 2
            """
        ).fetchall():
            flags.append({"box": name, "class": row[0], "flag": row[1], "segments": row[2], "km": row[3]})
        for row in con.execute(
            f"""
            SELECT class, count(*), count(names.primary),
                   count(*) FILTER (WHERE len(list_filter(coalesce(sources, []), lambda s: s.dataset = 'OpenStreetMap')) > 0),
                   count(*) FILTER (WHERE len(coalesce(level_rules, [])) > 0),
                   count(*) FILTER (WHERE len(coalesce(routes, [])) > 0)
            FROM {src} GROUP BY 1 ORDER BY 1
            """
        ).fetchall():
            filled.append({"box": name, "class": row[0], "segments": row[1], "name": row[2], "osm_id": row[3],
                           "level_rules": row[4], "routes": row[5]})
    for fname, rows in (("schema-classes.csv", classes), ("schema-flags.csv", flags), ("schema-filled.csv", filled)):
        out = DATA / fname
        with out.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"== {fname}")
        print(out.read_text())


def count(dest: Path) -> dict:
    """Rail rows per 10° block, without the bbox columns (4.8 GB in this release).

    Reads only `subtype` and `class` (about 125 MB) with each row's file and row number, and places each row in
    the block of its row group's bbox centre, from the footers, as roads/seed.py footers does.
    """
    con = connect()
    started = time.perf_counter()
    path = SOURCE["path"]
    con.execute(
        f"""
        CREATE TABLE groups AS
        SELECT file_name, row_group_id, any_value(row_group_num_rows) AS rows,
               (min(CASE WHEN path_in_schema = 'bbox, xmin' THEN TRY_CAST(stats_min_value AS DOUBLE) END)
                + max(CASE WHEN path_in_schema = 'bbox, xmax' THEN TRY_CAST(stats_max_value AS DOUBLE) END)) / 2 AS lon,
               (min(CASE WHEN path_in_schema = 'bbox, ymin' THEN TRY_CAST(stats_min_value AS DOUBLE) END)
                + max(CASE WHEN path_in_schema = 'bbox, ymax' THEN TRY_CAST(stats_max_value AS DOUBLE) END)) / 2 AS lat
        FROM parquet_metadata('{path}') GROUP BY ALL
        """
    )
    con.execute(
        """
        CREATE TABLE groups2 AS SELECT *, sum(rows) OVER (PARTITION BY file_name ORDER BY row_group_id) - rows AS first_row,
               CASE WHEN lon IS NULL THEN 'unknown'
                    ELSE CAST(CAST(floor((lat + 90) / 10) * 10 - 90 AS INT) AS VARCHAR) || '_' ||
                         CAST(CAST(floor((lon + 180) / 10) * 10 - 180 AS INT) AS VARCHAR) END AS block
        FROM groups
        """
    )
    con.execute(
        f"""
        CREATE TABLE rail AS SELECT filename AS file_name, file_row_number, class FROM
        read_parquet('{path}', filename = true, file_row_number = true) WHERE subtype = 'rail'
        """
    )
    rows = con.execute(
        """
        SELECT g.block, r.class, count(*) FROM rail r JOIN groups2 g
          ON g.file_name = r.file_name AND r.file_row_number >= g.first_row AND r.file_row_number < g.first_row + g.rows
        GROUP BY ALL ORDER BY 1, 2
        """
    ).fetchall()
    blocks: dict[str, dict] = {}
    for block, cls, n in rows:
        blocks.setdefault(block, {})[cls] = int(n)
    by_class: dict[str, int] = {}
    for classes in blocks.values():
        for cls, n in classes.items():
            by_class[cls] = by_class.get(cls, 0) + n
    record = {"by_class": dict(sorted(by_class.items())), "blocks_with_rail": len(blocks),
              "wall_seconds": round(time.perf_counter() - started, 1),
              "peak_memory_bytes": roads_seed.peak_memory_bytes(), "blocks": dict(sorted(blocks.items()))}
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(record, indent=1))
    return record


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("box")
    b.add_argument("name")
    b.add_argument("--force", action="store_true")
    a = sub.add_parser("all")
    a.add_argument("--force", action="store_true")
    sub.add_parser("schema")
    sub.add_parser("seed")
    sub.add_parser("count")
    args = p.parse_args()
    boxes = load_boxes()
    if args.cmd == "box":
        write_box(args.name, boxes[args.name], args.force)
    elif args.cmd == "all":
        for name, box in boxes.items():
            if box["kind"] == "window":
                write_box(name, box, args.force)
    elif args.cmd == "schema":
        schema([n for n, b in boxes.items() if b["kind"] == "window"])
    elif args.cmd == "count":
        record = count(DATA / "count.json")
        print(json.dumps({k: v for k, v in record.items() if k != "blocks"}))
    elif args.cmd == "seed":
        for name, box in boxes.items():
            if box["kind"] == "window":
                write_seed(name)


if __name__ == "__main__":
    main()
