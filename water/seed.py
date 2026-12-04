#!/usr/bin/env python3
"""Read the sample windows for the Water recipes, and count what they hold.

  python water/seed.py infra          water and utility rows of the Energy seed blocks under each window: data/water/infra/<name>.parquet
  python water/seed.py landuse        every Overture base/land_use row in each window: data/water/landuse/<name>.parquet
  python water/seed.py basewater      every Overture base/water row in each window: data/water/basewater/<name>.parquet
  python water/seed.py gdw            Global Dam Watch barriers and reservoirs in each window: data/water/gdw/<name>-{barriers,reservoirs}.parquet
  python water/seed.py schema         rows by subtype, class and geometry type, and source_tags keys: data/water/schema-*.csv
  python water/seed.py gdw-seed       the global Global Dam Watch seed: data/water/gdw-seed/{barriers,reservoirs}.parquet
  python water/seed.py gdw-seed --upload    and copy it, with its record, to the recipe's seed path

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


def block_query(source: str, block_bounds, dams: str | None = None) -> str:
    """The global water seed rows of one 10° block: the kept base/water rows whose bbox centre is in it, as roads.

    With `dams`, a table of OpenStreetMap dam geometries, the water polygons, ponds and lakes that a dam touches are
    kept too (version 2), and those named as a dam, reservoir or pond (version 3), touched or not. The dams should be
    those of the block and its neighbours, since a row may reach past it.
    """
    import rules  # water/rules.py

    centre, order = roads_seed.centre_filter(block_bounds)
    where = f"{bbox_where(block_bounds)} AND {centre}"
    if dams is None:
        return f"""
            {WINDOW_SELECT} FROM {source}
            WHERE {where} AND {rules.water_seed_where()}
            ORDER BY {order}
        """
    return f"""
        WITH rows AS MATERIALIZED (
            {WINDOW_SELECT}, {rules.touchable_where()} AS touchable FROM {source}
            WHERE {where} AND ({rules.water_seed_where()} OR {rules.touchable_where()})
        ),
        touched AS (
            SELECT DISTINCT r.id FROM rows r JOIN {dams} d ON ST_DWithin(r.geometry, d.geometry, {rules.TOUCH_DEG})
            WHERE r.touchable
        )
        SELECT * EXCLUDE (touchable) FROM rows WHERE NOT touchable OR id IN (SELECT id FROM touched) OR {rules.name_listed()}
        ORDER BY {order}
    """


def touched_rows(by_class: dict[str, int]) -> int:
    """The seed rows a dam touches or that are named as a dam, reservoir or pond: the water polygons, ponds and
    lakes, which version 1 did not keep."""
    import rules  # water/rules.py

    return sum(by_class.get(f"{s}/{c}", 0) for s, c in rules.TOUCHED_KINDS)


def write_block(con, source: str, block_bounds, dest: Path, dams: str | None = None) -> dict:
    """One block's water seed at dest, and its rows by subtype and class. No file when there is no row."""
    started = time.perf_counter()
    dest.parent.mkdir(parents=True, exist_ok=True)
    con.execute(f"COPY ({block_query(source, block_bounds, dams)}) TO '{dest}' (FORMAT parquet, COMPRESSION zstd)")
    seconds = time.perf_counter() - started
    by_class = con.execute(
        f"SELECT subtype || '/' || class, count(*) FROM read_parquet('{dest}') GROUP BY 1 ORDER BY 1"
    ).fetchall()
    rows = int(sum(n for _, n in by_class))
    stored = dest.stat().st_size
    if rows == 0:
        dest.unlink()
        stored = 0
    by_class = {k: int(v) for k, v in by_class}
    record = {"rows": rows, "bytes": stored, "seconds": round(seconds, 1), "by_class": by_class,
              "touched_rows": touched_rows(by_class)}
    if dams is not None and stored:
        import rules  # water/rules.py

        record["named_rows"] = int(con.execute(
            f"SELECT count(*) FROM read_parquet('{dest}') WHERE {rules.touchable_where()} AND {rules.name_listed()}"
        ).fetchone()[0])
    return record


GDW_PARTS = {"barriers": "GDW_barriers_v1_0", "reservoirs": "GDW_reservoirs_v1_0"}


def gdw_seed(upload: bool) -> dict:
    """Both Global Dam Watch layers whole, as GeoParquet with a double-precision `bbox`, for every sprout task."""
    import rules  # water/rules.py

    con = roads_seed.connect()
    out = DATA / "gdw-seed"
    out.mkdir(parents=True, exist_ok=True)
    record = {"release": rules.DAMS["sources"]["gdw"]["release"], "parts": {}}
    for part, layer in GDW_PARTS.items():
        raw, dest = out / f"{part}-raw.parquet", out / f"{part}.parquet"
        raw.unlink(missing_ok=True)
        subprocess.run(["ogr2ogr", "-f", "Parquet", "-lco", "GEOMETRY_NAME=geometry", str(raw), str(GDW), layer], check=True)
        con.execute(
            f"COPY (SELECT * EXCLUDE (geometry, geometry_bbox), "
            f"{{'xmin': ST_XMin(geometry), 'ymin': ST_YMin(geometry), 'xmax': ST_XMax(geometry), 'ymax': ST_YMax(geometry)}} AS bbox, "
            f"geometry FROM read_parquet('{raw}')) TO '{dest}' (FORMAT parquet, COMPRESSION zstd)"
        )
        raw.unlink()
        rows = con.execute(f"SELECT count(*) FROM read_parquet('{dest}')").fetchone()[0]
        record["parts"][part] = {"rows": int(rows), "bytes": dest.stat().st_size}
    record["written"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    (out / "record.json").write_text(json.dumps(record, indent=1) + "\n")
    print(json.dumps(record))
    if upload:
        path = rules.DAMS["seed"]["gdw"]["path"]
        for name in (*(f"{p}.parquet" for p in GDW_PARTS), "record.json"):
            subprocess.run(["gcloud", "storage", "cp", str(out / name), path + name], check=True)
    return record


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
    p.add_argument("cmd", choices=["infra", "landuse", "basewater", "gdw", "schema", "gdw-seed"])
    p.add_argument("--force", action="store_true")
    p.add_argument("--upload", action="store_true")
    args = p.parse_args()
    if args.cmd == "gdw-seed":
        sys.path.append(str(HERE))
        gdw_seed(args.upload)
        return
    names = windows()
    if args.cmd in ("landuse", "basewater"):
        overture({"landuse": "land_use", "basewater": "water"}[args.cmd], args.cmd, names, args.force)
    else:
        {"infra": infra, "gdw": gdw, "schema": schema}[args.cmd](names)


if __name__ == "__main__":
    main()
