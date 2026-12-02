#!/usr/bin/env python3
"""Read the sample windows for the Water recipes, and count what they hold.

  python water/seed.py infra          water and utility rows of the Energy seed blocks under each window: data/water/infra/<name>.parquet
  python water/seed.py landuse        every Overture base/land_use row in each window: data/water/landuse/<name>.parquet
  python water/seed.py basewater      every Overture base/water row in each window: data/water/basewater/<name>.parquet
  python water/seed.py gdw            Global Dam Watch barriers and reservoirs in each window: data/water/gdw/<name>-{barriers,reservoirs}.parquet
  python water/seed.py schema         rows by subtype, class and geometry type, and source_tags keys: data/water/schema-*.csv

The Energy seed blocks are copied once to data/water/seed-blocks/ (gcloud storage cp). Overture land use and water are read from
their public bucket, only the row groups whose bbox meets a window. Global Dam Watch v1.0 is unzipped in data/water/gdw/.
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "roads"))

import blocks  # noqa: E402
import seed as roads_seed  # noqa: E402

DATA = ROOT / "data" / "water"
BOXES = HERE / "boxes.yaml"
RELEASE = "2026-10-21.0"
SEED = f"gs://nature-watch-bucket/seeds/infrastructure/overture/{RELEASE}/"
THEMES = {kind: f"s3://overturemaps-us-west-2/release/{RELEASE}/theme=base/type={kind}/*.parquet"
          for kind in ("land_use", "water")}
# A window row: the columns a card may need. The OpenStreetMap id is the first source record without its version.
WINDOW_SELECT = """
    SELECT id, subtype, class, names.primary AS name,
           split_part(list_filter(coalesce(sources, []), lambda s: s.dataset = 'OpenStreetMap')[1].record_id, '@', 1) AS osm_id,
           source_tags, bbox, geometry
"""
GDW = DATA / "gdw" / "GDW_v1_0.gdb"
SUBTYPES = ("water", "utility")


def load_boxes() -> dict[str, dict]:
    import yaml

    return {b["name"]: b for b in yaml.safe_load(BOXES.read_text())["boxes"]}


def windows() -> dict[str, dict]:
    return {n: b for n, b in load_boxes().items() if b["kind"] == "window"}


def bbox_where(bounds) -> str:
    west, south, east, north = bounds
    return f"bbox.xmin <= {east} AND bbox.xmax >= {west} AND bbox.ymin <= {north} AND bbox.ymax >= {south}"


def blocks_under(bounds, margin: float = 1.0) -> list[str]:
    """Seed blocks that may hold a row reaching the window. A row is stored in the block of its bbox centre,
    so a long canal can sit in a neighbour block. The margin takes the neighbours within it."""
    west, south, east, north = bounds
    names = set()
    for lon in (west - margin, east + margin):
        for lat in (south - margin, north + margin):
            names.add(blocks.of_point(lon, lat))
    return sorted(names)


def infra(names: dict[str, dict]) -> None:
    con = roads_seed.connect()
    for name, box in names.items():
        files = [DATA / "seed-blocks" / f"{b}.parquet" for b in blocks_under(box["bounds"])]
        missing = [f.name for f in files if not f.exists()]
        if missing:
            sys.exit(f"{name}: copy {missing} from {SEED} to data/water/seed-blocks/ first")
        dest = DATA / "infra" / f"{name}.parquet"
        dest.parent.mkdir(parents=True, exist_ok=True)
        src = "read_parquet([" + ", ".join(f"'{f}'" for f in files) + "])"
        subtypes = ", ".join(f"'{s}'" for s in SUBTYPES)
        con.execute(
            f"COPY (SELECT * FROM {src} WHERE subtype IN ({subtypes}) AND {bbox_where(box['bounds'])} "
            f"ORDER BY subtype, class, id) TO '{dest}' (FORMAT parquet, COMPRESSION zstd)"
        )
        rows = con.execute(f"SELECT count(*) FROM read_parquet('{dest}')").fetchone()[0]
        print(json.dumps({"box": name, "blocks": [f.stem for f in files], "rows": rows, "bytes": dest.stat().st_size}))


def overture(kind: str, folder: str, names: dict[str, dict], force: bool = False) -> None:
    """Every row of an Overture base theme in each window, from its public bucket."""
    con = roads_seed.connect()
    con.execute("SET s3_region='us-west-2'")
    for name, box in names.items():
        dest = DATA / folder / f"{name}.parquet"
        if dest.exists() and not force:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        started = time.perf_counter()
        con.execute(
            f"COPY ({WINDOW_SELECT} FROM read_parquet('{THEMES[kind]}') WHERE {bbox_where(box['bounds'])}) "
            f"TO '{dest}' (FORMAT parquet, COMPRESSION zstd)"
        )
        rows = con.execute(f"SELECT count(*) FROM read_parquet('{dest}')").fetchone()[0]
        print(json.dumps({"box": name, "rows": rows, "bytes": dest.stat().st_size,
                          "wall_seconds": round(time.perf_counter() - started, 1),
                          "peak_memory_bytes": roads_seed.peak_memory_bytes()}))


def gdw(names: dict[str, dict]) -> None:
    for name, box in names.items():
        for layer, part in (("GDW_barriers_v1_0", "barriers"), ("GDW_reservoirs_v1_0", "reservoirs")):
            dest = DATA / "gdw" / f"{name}-{part}.parquet"
            dest.unlink(missing_ok=True)
            subprocess.run(["ogr2ogr", "-f", "Parquet", "-lco", "GEOMETRY_NAME=geometry", str(dest), str(GDW), layer,
                            "-spat", *map(str, box["bounds"])], check=True)
            print(name, part, dest.stat().st_size)


def schema(names: dict[str, dict]) -> None:
    con = roads_seed.connect()
    classes, tags = [], []
    for name in names:
        for kind in ("infra", "landuse", "basewater"):
            path = DATA / kind / f"{name}.parquet"
            if not path.exists():
                continue
            src = f"read_parquet('{path}')"
            for row in con.execute(
                f"SELECT subtype, class, ST_GeometryType(geometry), count(*) FROM {src} GROUP BY ALL ORDER BY 1, 2, 3"
            ).fetchall():
                classes.append({"box": name, "theme": kind, "subtype": row[0], "class": row[1],
                                "geometry": str(row[2]), "rows": row[3]})
            if kind != "infra":
                continue
            for row in con.execute(
                f"""
                SELECT subtype, class, k, count(*) AS filled FROM (
                    SELECT subtype, class, unnest(map_keys(source_tags)) AS k FROM {src} WHERE source_tags IS NOT NULL
                ) GROUP BY ALL ORDER BY subtype, class, filled DESC
                """
            ).fetchall():
                tags.append({"box": name, "subtype": row[0], "class": row[1], "key": row[2], "filled": row[3]})
    for fname, rows in (("schema-classes.csv", classes), ("schema-tags.csv", tags)):
        out = DATA / fname
        with out.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"{out}: {len(rows)} rows")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["infra", "landuse", "basewater", "gdw", "schema"])
    p.add_argument("--force", action="store_true")
    args = p.parse_args()
    names = windows()
    if args.cmd in ("landuse", "basewater"):
        overture({"landuse": "land_use", "basewater": "water"}[args.cmd], args.cmd, names, args.force)
    else:
        {"infra": infra, "gdw": gdw, "schema": schema}[args.cmd](names)


if __name__ == "__main__":
    main()
