#!/usr/bin/env python3
"""Load the merged dam rows (dams/merge.py dams.parquet) into the Supabase `dams` table. Task 02 of Dam Years.

  python dams/load.py counts [--file F]   the file's rows by year source and barrier, and the table's row count
  python dams/load.py load [--file F]     replace every row of the table with the file's, in one transaction
  python dams/load.py check [--file F]    read-only: the table against the file, and what anon can do

--file defaults to the full run's data/dams/batch/all/merged/dams.parquet; pass --pilot for the pilot's.

The connection is naturewatch-app's importer's (supabase/import_wdpa.py open_connection), loaded from the app
checkout beside this repo: DATABASE_URL, the local stack by default, or SUPABASE_ACCESS_TOKEN for a short-lived
hosted login role. The table and its sources rows come from the app migration 20261214120000_dams.sql. A load runs as
the owner; anon and authenticated may only read.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

APP = Path(os.environ.get("NATUREWATCH_APP", ROOT.parent / "naturewatch-app"))
DATA = ROOT / "data" / "dams" / "batch"
COLUMNS = ("dam_id", "name", "other_names", "river", "iso3", "since", "before_year", "year_source", "year_url",
           "barrier", "height_m", "capacity_mcm", "power_mw", "main_use", "operator", "owner", "wikipedia")


def importer():
    path = APP / "supabase" / "import_wdpa.py"
    if not path.exists():
        raise SystemExit(f"{path} not found: check out naturewatch-app beside this repo, or set NATUREWATCH_APP")
    spec = importlib.util.spec_from_file_location("import_wdpa", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def file_rows(path: Path) -> list[tuple]:
    import duckdb

    con = duckdb.connect()
    return con.execute(f"SELECT {', '.join(COLUMNS)} FROM read_parquet('{path}') ORDER BY dam_id").fetchall()


def file_counts(rows: list[tuple]) -> dict:
    source, since, barrier = COLUMNS.index("year_source"), COLUMNS.index("since"), COLUMNS.index("barrier")
    by_source: dict[str, int] = {}
    by_barrier: dict[str, int] = {}
    for r in rows:
        if r[since]:
            by_source[r[source]] = by_source.get(r[source], 0) + 1
        by_barrier[r[barrier]] = by_barrier.get(r[barrier], 0) + 1
    return {"rows": len(rows), "since_by_source": dict(sorted(by_source.items())), "barrier": dict(sorted(by_barrier.items()))}


def table_counts(conn) -> dict:
    rows = conn.execute("select count(*) as n from public.dams").fetchone()["n"]
    by_source = {r["year_source"]: r["n"] for r in conn.execute(
        "select year_source, count(*) as n from public.dams where since is not null group by 1 order by 1").fetchall()}
    by_barrier = {r["barrier"]: r["n"] for r in conn.execute(
        "select barrier, count(*) as n from public.dams group by 1 order by 1").fetchall()}
    return {"rows": rows, "since_by_source": by_source, "barrier": by_barrier}


def command_counts(path: Path) -> dict:
    out = {"file": file_counts(file_rows(path))}
    conn = importer().open_connection()
    try:
        out["table_rows"] = conn.execute("select count(*) as n from public.dams").fetchone()["n"]
    finally:
        conn.rollback()
        conn.close()
    return out


def command_load(path: Path) -> dict:
    rows = file_rows(path)
    started = time.perf_counter()
    conn = importer().open_connection()
    try:
        with conn.transaction():
            deleted = conn.execute("delete from public.dams").rowcount
            with conn.cursor().copy(f"copy public.dams ({', '.join(COLUMNS)}) from stdin") as copy:
                for row in rows:
                    copy.write_row(row)
        loaded = conn.execute("select count(*) as n from public.dams").fetchone()["n"]
        conn.commit()
    finally:
        conn.close()
    return {"deleted": deleted, "loaded": loaded, "file_rows": len(rows), "seconds": round(time.perf_counter() - started, 1)}


def command_check(path: Path) -> dict:
    """Read-only: the counts match the file, anon reads a row with its source's title, and anon cannot write."""
    import psycopg

    expected = file_counts(file_rows(path))
    conn = importer().open_connection()
    try:
        found = table_counts(conn)
        size = conn.execute("select pg_total_relation_size('public.dams') as n").fetchone()["n"]
        conn.execute("select set_config('request.jwt.claims', '', true)")
        conn.execute("set local role anon")
        sample = conn.execute(
            "select d.dam_id, d.since, s.title from public.dams d left join public.sources s on s.id = d.year_source "
            "where d.since is not null order by d.dam_id limit 1").fetchone()
        try:
            with conn.transaction():
                conn.execute("insert into public.dams (dam_id, barrier) values ('osm:n0', 'unknown')")
            anon_writes = True
        except psycopg.errors.InsufficientPrivilege:
            anon_writes = False
    finally:
        conn.rollback()
        conn.close()
    result = {"file": expected, "table": found, "table_bytes": size, "anon_reads": sample, "anon_writes": anon_writes}
    result["ok"] = (found == expected and sample is not None and not anon_writes)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("counts", "load", "check"))
    parser.add_argument("--file", type=Path)
    parser.add_argument("--pilot", action="store_true")
    args = parser.parse_args()
    path = args.file or DATA / ("pilot" if args.pilot else "all") / "merged" / "dams.parquet"
    if not path.exists():
        raise SystemExit(f"{path} not found: run python dams/batch.py merge first")
    result = {"counts": command_counts, "load": command_load, "check": command_check}[args.command](path)
    print(json.dumps(result, indent=1, default=str))
    if args.command == "check" and not result["ok"]:
        raise SystemExit("check failed")


if __name__ == "__main__":
    main()
