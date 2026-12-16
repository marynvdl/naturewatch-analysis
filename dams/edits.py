#!/usr/bin/env python3
"""The approved dam edits of the app's `dam_edits` table (naturewatch-app, Dam Years task 04), which beat every source.

dams/batch.py merge reads them from the database into edits.csv beside the merged records, dams/merge.py applies that
file, and dams/load.py refuses a file whose edits are no longer the approved ones. Only dam_id, field, value and
source_url leave the database: no notes and no people.
"""
from __future__ import annotations

import csv
from pathlib import Path

NAME = "edits.csv"
COLUMNS = ("dam_id", "field", "value", "source_url")
FIELDS = ("since", "barrier")


def fetch(conn) -> list[dict]:
    """The approved edits, read-only, in a fixed order."""
    found = conn.execute("select dam_id, field, value, source_url from public.dam_edits "
                         "where review_status = 'approved' order by dam_id, field").fetchall()
    return [{c: r[c] or "" for c in COLUMNS} for r in found]


def write(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="") as handle:
        out = csv.DictWriter(handle, COLUMNS, lineterminator="\n")
        out.writeheader()
        out.writerows(rows)


def read(path: Path) -> list[dict]:
    with path.open(newline="") as handle:
        rows = [{c: r[c] or "" for c in COLUMNS} for r in csv.DictReader(handle)]
    for r in rows:
        if r["field"] not in FIELDS:
            raise SystemExit(f"{path.name}: {r['field']} is not a field an edit may set")
    return rows


def by_dam(rows: list[dict]) -> dict[str, dict[str, dict]]:
    """{dam_id: {field: edit}}"""
    out: dict[str, dict[str, dict]] = {}
    for r in rows:
        out.setdefault(r["dam_id"], {})[r["field"]] = r
    return out


def problems(approved: list[dict], merged: list[dict], dams: dict[str, dict]) -> list[str]:
    """Why a file must not be loaded: its edits are not the approved ones now, or a row does not hold its edit.
    dams: {dam_id: {since, barrier}} of the file."""
    key = lambda r: tuple(r[c] for c in COLUMNS)  # noqa: E731
    now, then = {key(r) for r in approved}, {key(r) for r in merged}
    out = [f"{k[0]} {k[1]} {k[2]}: approved after the merge" for k in sorted(now - then)]
    out += [f"{k[0]} {k[1]} {k[2]}: no longer approved" for k in sorted(then - now)]
    for dam_id, field, value, _ in sorted(now & then):
        row = dams.get(dam_id)
        if row is None:
            out.append(f"{dam_id} {field} {value}: the records have no such dam")
        elif str(row[field]) != value:
            out.append(f"{dam_id} {field} {value}: the file has {row[field]}")
    return out
