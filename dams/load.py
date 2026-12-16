#!/usr/bin/env python3
"""Load the merged dam rows (dams/merge.py dams.parquet) into the Supabase `dams` table. Task 02 of Dam Years.

  python dams/load.py counts [--file F]   the file's rows by year source and barrier, and the table's row count
  python dams/load.py compare [--file F]  the file's years, heights and capacities against Global Dam Watch, and the worst 20
  python dams/load.py load [--file F]     replace every row of the table with the file's, in one transaction
  python dams/load.py check [--file F]    read-only: the table against the file, and what anon can do

--file defaults to the full run's data/dams/batch/all-v2/merged/dams.parquet; pass --pilot for the pilot's.

The connection is naturewatch-app's importer's (supabase/import_wdpa.py open_connection), loaded from the app
checkout beside this repo: DATABASE_URL, the local stack by default, or SUPABASE_ACCESS_TOKEN for a short-lived
hosted login role. The table and its sources rows come from the app migration 20261214120000_dams.sql. A load runs as
the owner; anon and authenticated may only read. It refuses a file whose edits (edits.csv beside it) are not the
approved ones now, so an edit approved after the merge is not lost: run the merge again.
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

import edits  # noqa: E402

APP = Path(os.environ.get("NATUREWATCH_APP", ROOT.parent / "naturewatch-app"))
DATA = ROOT / "data" / "dams" / "batch"
GDW = ROOT / "data" / "water" / "gdw-seed" / "barriers.parquet"
OFF = {"height_m": 3, "capacity_mcm": 10}  # times apart that count as a disagreement
LIMITS = 0.01  # the share of a source's comparable values that may disagree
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


def disagreement(path: Path, gdw: Path) -> dict:
    """The file's values against Global Dam Watch's for the same dams, by year source: a count check cannot see a value
    that belongs to another dam. `failed` names the sources past LIMITS. Years are shown, not limited: a register often
    holds the first construction where Global Dam Watch holds a raising."""
    import duckdb

    con = duckdb.connect()
    con.execute(f"""CREATE TEMP TABLE pairs AS SELECT r.dam_id, r.name, coalesce(r.year_source, 'none') AS source,
        r.since, g.YEAR_DAM AS gdw_year, r.height_m, g.DAM_HGT_M AS gdw_height, r.capacity_mcm, g.CAP_MCM AS gdw_capacity,
        CASE WHEN r.height_m > 0 AND g.DAM_HGT_M > 0 THEN greatest(r.height_m / g.DAM_HGT_M, g.DAM_HGT_M / r.height_m) END AS height_times,
        CASE WHEN r.capacity_mcm > 0 AND g.CAP_MCM > 0
             THEN greatest(r.capacity_mcm / g.CAP_MCM, g.CAP_MCM / r.capacity_mcm) END AS capacity_times,
        CASE WHEN r.since IS NOT NULL AND g.YEAR_DAM > 0 THEN abs(r.since - g.YEAR_DAM) END AS year_gap
        FROM read_parquet('{path}') r JOIN read_parquet('{gdw}') g ON r.dam_id = 'gdw:' || g.GDW_ID""")
    out, failed = {}, []
    for source, n, years, year_off, heights, height_off, capacities, capacity_off in con.execute(f"""
            SELECT source, count(*), count(year_gap), count(*) FILTER (year_gap > 10),
                   count(height_times), count(*) FILTER (height_times > {OFF['height_m']}),
                   count(capacity_times), count(*) FILTER (capacity_times > {OFF['capacity_mcm']})
            FROM pairs GROUP BY 1 ORDER BY 2 DESC""").fetchall():
        out[source] = {"dams": n, "year_off_10": [year_off, years], "height_off": [height_off, heights],
                       "capacity_off": [capacity_off, capacities]}
        for field, (bad, of) in (("height_m", (height_off, heights)), ("capacity_mcm", (capacity_off, capacities))):
            if bad > 2 and of >= 50 and bad / of > LIMITS:
                failed.append(f"{source} {field}: {bad} of {of}")
    worst = con.execute("""SELECT dam_id, name, source, since, gdw_year, round(height_m, 1), gdw_height,
        round(capacity_mcm, 2), gdw_capacity FROM pairs
        ORDER BY greatest(coalesce(height_times, 1), coalesce(capacity_times, 1)) DESC LIMIT 20""").fetchall()
    return {"by_source": out, "worst": worst, "failed": failed}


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


def command_compare(path: Path) -> dict:
    return disagreement(path, GDW)


def command_load(path: Path) -> dict:
    if failed := disagreement(path, GDW)["failed"]:
        raise SystemExit("not loaded, too many values disagree with Global Dam Watch: " + "; ".join(failed))
    merged_edits = path.parent / edits.NAME
    if not merged_edits.exists():
        raise SystemExit(f"{merged_edits} not found: run the merge again")
    merged = edits.read(merged_edits)
    rows = file_rows(path)
    dams = {r[0]: dict(zip(COLUMNS, r)) for r in rows}
    started = time.perf_counter()
    conn = importer().open_connection()
    try:
        with conn.transaction():
            conn.execute("lock table public.dam_edits in share mode")  # no review while the rows are replaced
            if wrong := edits.problems(edits.fetch(conn), merged, dams):
                raise SystemExit("not loaded, the approved edits and the file differ, run the merge again: " + "; ".join(wrong[:20]))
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
    parser.add_argument("command", choices=("counts", "compare", "load", "check"))
    parser.add_argument("--file", type=Path)
    parser.add_argument("--pilot", action="store_true")
    args = parser.parse_args()
    path = args.file or DATA / ("pilot-v2" if args.pilot else "all-v2") / "merged" / "dams.parquet"
    if not path.exists():
        raise SystemExit(f"{path} not found: run python dams/batch.py merge first")
    result = {"counts": command_counts, "compare": command_compare, "load": command_load, "check": command_check}[args.command](path)
    print(json.dumps(result, indent=1, default=str))
    if args.command == "check" and not result["ok"]:
        raise SystemExit("check failed")


if __name__ == "__main__":
    main()
