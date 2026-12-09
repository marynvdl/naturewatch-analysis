#!/usr/bin/env python3
"""Read the oil and gas datasets for the Oil and Gas recipes, and count what they hold.

  python oil_gas/seed.py sources     the Global Energy Monitor files as GeoParquet: data/oil_gas/sources/gem_*.parquet
  python oil_gas/seed.py facts       counts, lengths, statuses and fields of each dataset: data/oil_gas/facts.json
  python oil_gas/seed.py windows     each dataset cut to each window: data/oil_gas/windows/<layer>-<name>.parquet
  python oil_gas/seed.py osm-counts  OpenStreetMap pipelines and tanks in each window, and their tags: data/oil_gas/osm-*.csv

The Global Energy Monitor trackers are downloaded through a form by the user, and OGIM once from Zenodo, to
data/oil_gas/{gem,ogim}/ (see oil_gas/README.md). OpenStreetMap rows are read from copies of the Energy seed blocks in
data/oil_gas/seed-blocks/.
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

DATA = ROOT / "data" / "oil_gas"
BOXES = HERE / "boxes.yaml"
RELEASE = "2026-10-21.0"
SEED = f"gs://nature-watch-bucket/seeds/infrastructure/overture/{RELEASE}/"
GEM = {
    "gem_oil": DATA / "gem" / "goit" / "GEM-GOIT-Oil-NGL-Pipelines-2026-07-21.gpkg",
    "gem_gas": DATA / "gem" / "ggit" / "GEM-GGIT-Gas-Pipelines-2026-10.gpkg",
    "gem_lng": DATA / "gem" / "ggit" / "GEM-GGIT-LNG-Terminals-2026-10.gpkg",
}
OGIM = DATA / "ogim" / "OGIM_v3.1.gpkg"
# The OGIM layers the comparison reads. Basins, the production table and the data catalog are left out.
OGIM_LAYERS = [
    "Oil_and_Natural_Gas_Pipelines", "Oil_and_Natural_Gas_Wells", "Natural_Gas_Compressor_Stations",
    "Gathering_and_Processing", "Crude_Oil_Refineries", "LNG_Facilities", "Petroleum_Terminals", "Stations_Other",
    "Tank_Battery", "Injection_and_Disposal", "Offshore_Platforms", "Natural_Gas_Flaring_Detections",
    "Oil_and_Natural_Gas_Fields", "Oil_and_Natural_Gas_License_Blocks", "ML_Oil_and_Natural_Gas_Well_Pads",
    "Equipment_and_Components",
]


def load_boxes() -> dict[str, dict]:
    import yaml

    return {b["name"]: b for b in yaml.safe_load(BOXES.read_text())["boxes"]}


def windows() -> dict[str, dict]:
    return {n: b for n, b in load_boxes().items() if b["kind"] == "window"}


def bbox_where(bounds) -> str:
    west, south, east, north = bounds
    return f"bbox.xmin <= {east} AND bbox.xmax >= {west} AND bbox.ymin <= {north} AND bbox.ymax >= {south}"


def blocks_under(bounds, margin: float = 1.0) -> list[str]:
    """Seed blocks that may hold a row reaching the window: a row sits in the block of its bbox centre."""
    west, south, east, north = bounds
    return sorted({blocks.of_point(lon, lat) for lon in (west - margin, east + margin)
                   for lat in (south - margin, north + margin)})


def ogr2parquet(src: Path, dest: Path, layer: str | None = None, spat=None) -> None:
    dest.unlink(missing_ok=True)
    cmd = ["ogr2ogr", "-f", "Parquet", "-lco", "GEOMETRY_NAME=geometry", "-t_srs", "EPSG:4326", "-dim", "XY",
           str(dest), str(src)]
    if layer:
        cmd.append(layer)
    if spat:
        cmd += ["-spat", *map(str, spat)]
    subprocess.run(cmd, check=True)


def sources() -> None:
    out = DATA / "sources"
    out.mkdir(parents=True, exist_ok=True)
    for name, path in GEM.items():
        ogr2parquet(path, out / f"{name}.parquet")
        print(name, (out / f"{name}.parquet").stat().st_size)


def facts() -> None:
    from osgeo import ogr

    ogr.UseExceptions()
    con = roads_seed.connect()
    result: dict = {"gem": {}, "ogim": {}}
    for name, path in GEM.items():
        src = f"read_parquet('{DATA / 'sources' / f'{name}.parquet'}')"
        lines = name != "gem_lng"
        length = "round(sum(ST_Length_Spheroid(geometry)) / 1e3)" if lines else "NULL"
        rows, km, routed = con.execute(f"SELECT count(*), {length}, count(geometry) FROM {src}").fetchone()
        entry = {"file": path.name, "bytes": path.stat().st_size, "rows": rows, "with_geometry": routed, "km": km,
                 "fields": [c[0] for c in con.execute(f"DESCRIBE SELECT * FROM {src}").fetchall()]}
        entry["status"] = {s: {"rows": n, "km": k} for s, n, k in con.execute(
            f"SELECT Status, count(*), {length} FROM {src} GROUP BY 1 ORDER BY 2 DESC").fetchall()}
        if lines:
            entry["route_accuracy"] = {a: {"rows": n, "km": k} for a, n, k in con.execute(
                f"SELECT RouteAccuracy, count(*), {length} FROM {src} GROUP BY 1 ORDER BY 2 DESC").fetchall()}
        result["gem"][name] = entry
    ds = ogr.Open(str(OGIM))
    result["ogim"]["bytes"] = OGIM.stat().st_size
    for i in range(ds.GetLayerCount()):
        layer = ds.GetLayerByIndex(i)
        defn = layer.GetLayerDefn()
        result["ogim"][layer.GetName()] = {
            "rows": layer.GetFeatureCount(),
            "geometry": ogr.GeometryTypeToName(layer.GetGeomType()),
            "fields": [defn.GetFieldDefn(j).GetName() for j in range(defn.GetFieldCount())],
        }
    dest = DATA / "facts.json"
    dest.write_text(json.dumps(result, indent=1, default=str))
    print(dest)


def cut_windows(names: dict[str, dict]) -> None:
    out = DATA / "windows"
    out.mkdir(parents=True, exist_ok=True)
    con = roads_seed.connect()
    for name, box in names.items():
        started = time.perf_counter()
        west, south, east, north = box["bounds"]
        env = f"ST_MakeEnvelope({west}, {south}, {east}, {north})"
        for gem in ("gem_oil", "gem_gas", "gem_lng"):
            dest = out / f"{gem}-{name}.parquet"
            con.execute(f"COPY (SELECT * FROM read_parquet('{DATA / 'sources' / f'{gem}.parquet'}') "
                        f"WHERE ST_Intersects(geometry, {env})) TO '{dest}' (FORMAT parquet, COMPRESSION zstd)")
        for layer in OGIM_LAYERS:
            ogr2parquet(OGIM, out / f"{layer}-{name}.parquet", layer, box["bounds"])
        files = [DATA / "seed-blocks" / f"{b}.parquet" for b in blocks_under(box["bounds"])]
        missing = [f.name for f in files if not f.exists()]
        if missing:
            sys.exit(f"{name}: copy {missing} from {SEED} to data/oil_gas/seed-blocks/ first")
        src = "read_parquet([" + ", ".join(f"'{f}'" for f in files) + "])"
        con.execute(f"COPY (SELECT * FROM {src} WHERE class IN ('pipeline', 'storage_tank', 'gasometer') "
                    f"AND {bbox_where(box['bounds'])}) TO '{out / f'osm-{name}.parquet'}' (FORMAT parquet, COMPRESSION zstd)")
        print(json.dumps({"box": name, "wall_seconds": round(time.perf_counter() - started, 1),
                          "peak_memory_bytes": roads_seed.peak_memory_bytes()}))


def osm_counts(names: dict[str, dict]) -> None:
    con = roads_seed.connect()
    by_tag, keys = [], []
    for name in names:
        src = f"read_parquet('{DATA / 'windows' / f'osm-{name}.parquet'}')"
        for row in con.execute(
            f"SELECT class, coalesce(source_tags['substance'], source_tags['content'], '') AS substance, count(*), "
            f"round(sum(CASE WHEN class = 'pipeline' THEN ST_Length_Spheroid(geometry) END) / 1e3, 1) "
            f"FROM {src} GROUP BY ALL ORDER BY 1, 3 DESC"
        ).fetchall():
            by_tag.append((name, *row))
        for row in con.execute(
            f"SELECT class, k, count(*) FROM (SELECT class, unnest(map_keys(source_tags)) AS k FROM {src}) "
            f"GROUP BY ALL HAVING count(*) > 2 ORDER BY 1, 3 DESC"
        ).fetchall():
            keys.append((name, *row))
    for fname, header, rows in (("osm-counts.csv", ["box", "class", "substance", "rows", "km"], by_tag),
                                ("osm-keys.csv", ["box", "class", "key", "rows"], keys)):
        with open(DATA / fname, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(header)
            writer.writerows(rows)
        print(DATA / fname, len(rows))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["sources", "facts", "windows", "osm-counts"])
    parser.add_argument("--box", help="one window name; default every window")
    args = parser.parse_args()
    names = windows()
    if args.box:
        names = {args.box: names[args.box]}
    {"sources": lambda: sources(), "facts": lambda: facts(), "windows": lambda: cut_windows(names),
     "osm-counts": lambda: osm_counts(names)}[args.step]()


if __name__ == "__main__":
    main()
