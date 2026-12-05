#!/usr/bin/env python3
"""Read the mine datasets and the Overture land use for the Mines recipe, and count what they hold.

  python mines/seed.py sources        each downloaded dataset as GeoParquet in EPSG:4326: data/mines/sources/<source>.parquet
  python mines/seed.py facts          feature count, area and fields of each dataset: data/mines/facts.json
  python mines/seed.py windows        each dataset cut to each window: data/mines/windows/<source>-<name>.parquet
  python mines/seed.py landuse        every Overture base/land_use row in each window: data/mines/landuse/<name>.parquet
  python mines/seed.py landuse-counts land-use rows by subtype and class, and source_tags keys: data/mines/landuse-*.csv
  python mines/seed.py satellite [--upload]   Tang and dated Xu whole, for every seed task: data/mines/seed-sources/,
                                     uploaded with a record to the recipe's seed path, sources/

The datasets are downloaded once to data/mines/{maus,tang,xu}/ (see mines/README.md). Overture land use is read from
its public bucket, only the row groups whose bbox meets a window.
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "roads"))

import seed as roads_seed  # noqa: E402


def _water_seed():
    """water/seed.py, loaded under its own name: it reads Overture land use in a window."""
    spec = importlib.util.spec_from_file_location("water_seed", ROOT / "water" / "seed.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


DATA = ROOT / "data" / "mines"
BOXES = HERE / "boxes.yaml"
# Each dataset as downloaded, and the ogr2ogr options that bring it to EPSG:4326 2D polygons.
SOURCES = {
    "maus": DATA / "maus" / "global_mining_polygons_v2.gpkg",
    "tang": DATA / "tang" / "74548_projected polygons.shp",
    "xu": DATA / "xu" / "Global_mine_polygons_74726" / "Global_mine_polygons_74726.shp",
}
XU_YEARS = DATA / "xu" / "polygon_year_damage_reclamation_74726.csv"


def load_boxes() -> dict[str, dict]:
    import yaml

    return {b["name"]: b for b in yaml.safe_load(BOXES.read_text())["boxes"]}


def windows() -> dict[str, dict]:
    return {n: b for n, b in load_boxes().items() if b["kind"] == "window"}


def sources() -> None:
    out = DATA / "sources"
    out.mkdir(parents=True, exist_ok=True)
    for name, path in SOURCES.items():
        dest = out / f"{name}.parquet"
        dest.unlink(missing_ok=True)
        subprocess.run(["ogr2ogr", "-f", "Parquet", "-lco", "GEOMETRY_NAME=geometry", "-t_srs", "EPSG:4326",
                        "-dim", "XY", "-makevalid", "-nlt", "PROMOTE_TO_MULTI", str(dest), str(path)], check=True)
        print(name, dest.stat().st_size)


def facts() -> None:
    con = roads_seed.connect()
    result = {}
    for name in SOURCES:
        src = f"read_parquet('{DATA / 'sources' / f'{name}.parquet'}')"
        rows, km2, invalid = con.execute(
            f"SELECT count(*), sum(ST_Area_Spheroid(geometry)) / 1e6, count(*) FILTER (WHERE NOT ST_IsValid(geometry)) "
            f"FROM {src}"
        ).fetchone()
        columns = [c[0] for c in con.execute(f"DESCRIBE SELECT * FROM {src}").fetchall()]
        result[name] = {"features": rows, "km2": round(km2, 1), "invalid": invalid, "columns": columns,
                        "download_bytes": sum(p.stat().st_size for p in SOURCES[name].parent.glob("*") if p.is_file())}
    tang = f"read_parquet('{DATA / 'sources' / 'tang.parquet'}')"
    result["tang"]["named"] = con.execute(f"SELECT count(*) FROM {tang} WHERE nullif(trim(Name), '') IS NOT NULL").fetchone()[0]
    xu = f"read_parquet('{DATA / 'sources' / 'xu.parquet'}')"
    result["xu"]["status"] = dict(con.execute(f"SELECT status, count(*) FROM {xu} GROUP BY 1 ORDER BY 1").fetchall())
    (DATA / "facts.json").write_text(json.dumps(result, indent=2, default=str))
    print(json.dumps(result, indent=2, default=str))


def cut(names: dict[str, dict]) -> None:
    con = roads_seed.connect()
    out = DATA / "windows"
    out.mkdir(parents=True, exist_ok=True)
    for name, box in names.items():
        west, south, east, north = box["bounds"]
        for source in SOURCES:
            dest = out / f"{source}-{name}.parquet"
            src = f"read_parquet('{DATA / 'sources' / f'{source}.parquet'}')"
            extra = ""
            if source == "xu":
                extra = f" JOIN read_csv('{XU_YEARS}') y ON y.polygon_id = s.Row"
            con.execute(
                f"COPY (SELECT s.*{', y.* EXCLUDE (polygon_id)' if extra else ''} FROM {src} s{extra} "
                f"WHERE ST_Intersects(s.geometry, ST_MakeEnvelope({west}, {south}, {east}, {north}))) "
                f"TO '{dest}' (FORMAT parquet, COMPRESSION zstd)"
            )
            rows, km2 = con.execute(
                f"SELECT count(*), coalesce(sum(ST_Area_Spheroid(geometry)), 0) / 1e6 FROM read_parquet('{dest}')"
            ).fetchone()
            print(json.dumps({"box": name, "source": source, "rows": rows, "km2": round(km2, 2)}))


def landuse(names: dict[str, dict], force: bool) -> None:
    water = _water_seed()
    water.DATA = DATA
    water.overture("land_use", "landuse", names, force)


def landuse_counts(names: dict[str, dict]) -> None:
    con = roads_seed.connect()
    classes, tags = [], []
    for name in names:
        src = f"read_parquet('{DATA / 'landuse' / f'{name}.parquet'}')"
        for row in con.execute(
            f"SELECT subtype, class, ST_GeometryType(geometry), count(*), sum(ST_Area_Spheroid(geometry)) / 1e6 "
            f"FROM {src} GROUP BY ALL ORDER BY 1, 2, 3"
        ).fetchall():
            classes.append({"box": name, "subtype": row[0], "class": row[1], "geometry": str(row[2]),
                            "rows": row[3], "km2": round(row[4] or 0, 2)})
        for row in con.execute(
            f"""
            SELECT subtype, class, k, count(*) AS filled FROM (
                SELECT subtype, class, unnest(map_keys(source_tags)) AS k FROM {src}
                WHERE source_tags IS NOT NULL AND subtype IN ('resource_extraction', 'developed', 'landfill')
                   OR class IN ('quarry', 'mine', 'mineshaft', 'brownfield', 'landfill', 'salt_pond')
            ) GROUP BY ALL ORDER BY subtype, class, filled DESC
            """
        ).fetchall():
            tags.append({"box": name, "subtype": row[0], "class": row[1], "key": row[2], "filled": row[3]})
    for fname, rows in (("landuse-classes.csv", classes), ("landuse-tags.csv", tags)):
        out = DATA / fname
        with out.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"{out}: {len(rows)} rows")


def satellite(upload: bool) -> dict:
    """Tang (OBJECTID) and Xu (Row, status, since) whole, with a `bbox` struct, as the seed tasks read them."""
    import rules  # mines/rules.py

    con = roads_seed.connect()
    out = DATA / "seed-sources"
    out.mkdir(parents=True, exist_ok=True)
    bbox = ("{'xmin': ST_XMin(geometry), 'ymin': ST_YMin(geometry), 'xmax': ST_XMax(geometry), "
            "'ymax': ST_YMax(geometry)} AS bbox")
    queries = {
        "tang": f"SELECT OBJECTID, {bbox}, geometry FROM read_parquet('{DATA / 'sources' / 'tang.parquet'}')",
        "xu": f"""SELECT s.Row, s.status::INTEGER AS status, ({rules.since_sql()})::INTEGER AS since, {bbox}, s.geometry
                  FROM read_parquet('{DATA / 'sources' / 'xu.parquet'}') s
                  JOIN read_csv('{XU_YEARS}') y ON y.polygon_id = s.Row""",
    }
    record = {"recipe": rules.RECIPE["id"], "parts": {}}
    for name, query in queries.items():
        dest = out / f"{name}.parquet"
        con.execute(f"COPY ({query} ORDER BY 1) TO '{dest}' (FORMAT parquet, COMPRESSION zstd)")
        rows = con.execute(f"SELECT count(*) FROM read_parquet('{dest}')").fetchone()[0]
        record["parts"][name] = {"rows": int(rows), "bytes": dest.stat().st_size}
    record["parts"]["xu"]["dated"] = int(con.execute(
        f"SELECT count(since) FROM read_parquet('{out / 'xu.parquet'}')").fetchone()[0])
    (out / "record.json").write_text(json.dumps(record, indent=1) + "\n")
    print(json.dumps(record))
    if upload:
        dest = rules.RECIPE["seed"]["path"] + "sources/"
        for name in ("tang.parquet", "xu.parquet", "record.json"):
            subprocess.run(["gcloud", "storage", "cp", str(out / name), dest + name], check=True)
        print(f"uploaded to {dest}")
    return record


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["sources", "facts", "windows", "landuse", "landuse-counts", "satellite"])
    p.add_argument("--force", action="store_true")
    p.add_argument("--upload", action="store_true")
    args = p.parse_args()
    if args.cmd == "satellite":
        sys.path.append(str(HERE))
        satellite(args.upload)
    elif args.cmd == "sources":
        sources()
    elif args.cmd == "facts":
        facts()
    elif args.cmd == "windows":
        cut(windows())
    elif args.cmd == "landuse":
        landuse(windows(), args.force)
    else:
        landuse_counts(windows())


if __name__ == "__main__":
    main()
