#!/usr/bin/env python3
"""Barrier signals and the proposed barrier class per dam, on the model output (dams/model.py).

  python dams/barrier.py kruger      data/dams/model/barrier-<name>.parquet and a JSON summary

Signals:
  gdw_type      Global Dam Watch DAM_TYPE: Dam, Lock, Low Permeable Dam (both as defined in GROD, Yang et al. 2022),
                Lake Control Dam.
  gdw_instream  Global Dam Watch INSTREAM: Instream or Offstream, against a RiverATLAS reach.
  dor_pc        Global Dam Watch degree of regulation in percent (-99 missing).
  walls         The dam has an OpenStreetMap wall.
  crosses       An OpenStreetMap wall or reservoir meets a stream or river line of Overture base/water. Only where a
                window read holds those lines (data/water/basewater/<window>.parquet); otherwise NULL.

Proposed class, after the imagery check (dams/README.md): OpenStreetMap misses most small streams, so a dam that meets
no stream line is not offstream; 4 of 8 such dams checked had a wall across an unmapped drainage line.
  partial    GROD Lock or Low Permeable Dam: water passes over or through the barrier.
  offstream  Global Dam Watch Offstream: it floods land but blocks no RiverATLAS river.
  full       Global Dam Watch Dam or Lake Control Dam, instream; an OpenStreetMap dam with a wall (a wall is built across
             the flow); an OpenStreetMap reservoir without a wall that meets a stream or river line.
  unknown    an OpenStreetMap reservoir without a wall that meets no stream line, or where no lines were read.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

HERE = Path(__file__).parent
DATA = HERE.parent / "data" / "dams"
WATER = HERE.parent / "data" / "water"
GDW = WATER / "gdw-seed" / "barriers.parquet"
RIVER_KINDS = ("stream", "river")  # Overture base/water subtypes drawn as lines


def classify(gdw_type: str | None, gdw_instream: str | None, walls: bool | None, crosses: bool | None) -> str:
    """The proposed barrier class from the signals (see the module docstring)."""
    if gdw_type in ("Lock", "Low Permeable Dam"):
        return "partial"
    if gdw_type is not None:
        return "offstream" if gdw_instream == "Offstream" else "full"
    if walls or crosses:
        return "full"
    return "unknown"


def build(name: str) -> dict:
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    con.create_function("classify", classify, ["VARCHAR", "VARCHAR", "BOOLEAN", "BOOLEAN"], "VARCHAR", null_handling="special")
    shapes = DATA / "model" / f"shapes-{name}.parquet"
    rivers = WATER / "basewater" / f"{name}.parquet"
    if rivers.exists():
        con.execute(f"""CREATE TABLE river AS SELECT geometry FROM read_parquet('{rivers}')
                        WHERE subtype IN ({', '.join(f"'{k}'" for k in RIVER_KINDS)})
                          AND ST_GeometryType(geometry)::VARCHAR LIKE '%LINESTRING'""")
        crosses = f"""
            SELECT dam_id, bool_or(EXISTS (SELECT 1 FROM river r WHERE ST_Intersects(r.geometry, s.geometry))) AS crosses
            FROM read_parquet('{shapes}') s WHERE source = 'osm' OR role = 'wall' GROUP BY dam_id"""
    else:
        crosses = f"SELECT DISTINCT dam_id, NULL::BOOLEAN AS crosses FROM read_parquet('{shapes}')"
    out = DATA / "model" / f"barrier-{name}.parquet"
    con.execute(f"""
        COPY (
            WITH ids AS (SELECT DISTINCT dam_id FROM read_parquet('{shapes}')),
            g AS (SELECT 'gdw:' || GDW_ID AS dam_id, DAM_TYPE AS gdw_type, INSTREAM AS gdw_instream, DOR_PC AS dor_pc,
                         POWER_MW AS power_mw FROM read_parquet('{GDW}')),
            c AS ({crosses}),
            w AS (SELECT dam_id, walls > 0 AS walls FROM read_parquet('{DATA / 'model' / f'dams-{name}.parquet'}'))
            SELECT ids.dam_id, g.gdw_type, g.gdw_instream, g.dor_pc, g.power_mw, w.walls, c.crosses,
                   classify(g.gdw_type, g.gdw_instream, w.walls, c.crosses) AS barrier
            FROM ids LEFT JOIN g USING (dam_id) LEFT JOIN c USING (dam_id) LEFT JOIN w USING (dam_id)
        ) TO '{out}' (FORMAT parquet)
    """)
    b = f"read_parquet('{out}')"
    result = {
        "window": name,
        "rivers_read": rivers.exists(),
        "barrier": dict(con.execute(f"SELECT barrier, count(*) FROM {b} GROUP BY 1 ORDER BY 1").fetchall()),
        "by_source": [list(r) for r in con.execute(
            f"SELECT split_part(dam_id, ':', 1), barrier, count(*) FROM {b} GROUP BY ALL ORDER BY ALL").fetchall()],
    }
    works = (WATER / "features" / f"water-works-{name}.parquet") if name != "za" else DATA / "features" / "works-za.parquet"
    if works.exists():
        result["weirs"] = con.execute(f"SELECT count(*) FROM read_parquet('{works}') WHERE kind = 'weir'").fetchone()[0]
    (DATA / "model" / f"barrier-summary-{name}.json").write_text(json.dumps(result, indent=1))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name")
    print(json.dumps(build(parser.parse_args().name)))


if __name__ == "__main__":
    main()
