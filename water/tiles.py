#!/usr/bin/env python3
"""The Water tiles, approved by the user on 2 December 2026 after the sample. The sample: one vector archive with three layers, from the window features (water/sprout.py features).

  python water/tiles.py orange      data/water/tiles/water-orange.pmtiles

dams        Each dam is a point to POINT_MAX_ZOOM, from MIN_ZOOM for Global Dam Watch and OSM_DAM_MIN_ZOOM for OpenStreetMap, carrying `source` and `name`, then its own shape with the card.
            An OpenStreetMap dam matched to a Global Dam Watch dam has no point of its own: the Global Dam Watch
            point stands for it, and its line carries only `gdw_id` once shapes show.
reservoirs  Polygons at every zoom, with `source` and `area_km2`, and the card after POINT_MAX_ZOOM.
works       Lines and ponds from WORKS_MIN_ZOOM, with `kind`, and the card after POINT_MAX_ZOOM.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "roads"))
sys.path.insert(0, str(HERE.parent / "tiles"))
sys.path.append(str(HERE))

import pyramid  # noqa: E402
import rules  # noqa: E402
import seed as roads_seed  # noqa: E402

DATA = HERE.parent / "data" / "water"
_tiles = rules.DAMS["tiles"]
_works = rules.WORKS["tiles"]["layers"]["works"]
MIN_ZOOM = _tiles["min_zoom"]
MAX_ZOOM = _tiles["max_zoom"]
POINT_MAX_ZOOM = _tiles["layers"]["dams"]["point_max_zoom"]  # dams are dots to here, shapes from the next zoom
OSM_DAM_MIN_ZOOM = _tiles["layers"]["dams"]["osm_dot_min_zoom"]  # OpenStreetMap dams join the dots here
WORKS_MIN_ZOOM = _works["min_zoom"]
# Cards start where dams become shapes.
assert _tiles["layers"]["reservoirs"]["card_min_zoom"] == _works["card_min_zoom"] == POINT_MAX_ZOOM + 1


def clean(props: dict) -> dict:
    return {k: v for k, v in props.items() if v is not None and v != ""}


def features(name: str):
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    dams = DATA / "features" / f"dams-{name}.parquet"
    columns = [c for c in rules.DAM_COLUMNS]
    for row in con.execute(
        f"SELECT {', '.join(columns)}, ST_AsGeoJSON(geometry), ST_AsGeoJSON(ST_PointOnSurface(geometry)) FROM read_parquet('{dams}')"
    ).fetchall():
        props = clean(dict(zip(columns, row[: len(columns)])))
        shape, point = json.loads(row[-2]), json.loads(row[-1])
        kind = props.pop("kind")
        if kind == "reservoir":
            low = {k: props[k] for k in ("source", "area_km2") if k in props}
            yield {"type": "Feature", "properties": low, "geometry": shape,
                   "tippecanoe": {"layer": "reservoirs", "minzoom": MIN_ZOOM, "maxzoom": POINT_MAX_ZOOM}}
            yield {"type": "Feature", "properties": props, "geometry": shape,
                   "tippecanoe": {"layer": "reservoirs", "minzoom": POINT_MAX_ZOOM + 1, "maxzoom": MAX_ZOOM}}
            continue
        matched = props["source"] == "osm" and "gdw_id" in props
        if not matched:
            low = {k: props[k] for k in ("source", "name") if k in props}
            first = MIN_ZOOM if props["source"] == "gdw" else OSM_DAM_MIN_ZOOM
            yield {"type": "Feature", "properties": low, "geometry": point,
                   "tippecanoe": {"layer": "dams", "minzoom": first, "maxzoom": POINT_MAX_ZOOM}}
        card = {"source": "osm", "gdw_id": props["gdw_id"]} if matched else props
        yield {"type": "Feature", "properties": card, "geometry": shape,
               "tippecanoe": {"layer": "dams", "minzoom": POINT_MAX_ZOOM + 1, "maxzoom": MAX_ZOOM}}
    works = DATA / "features" / f"water-works-{name}.parquet"
    columns = rules.WORK_COLUMNS
    for row in con.execute(f"SELECT {', '.join(columns)}, ST_AsGeoJSON(geometry) FROM read_parquet('{works}')").fetchall():
        props = clean(dict(zip(columns, row[: len(columns)])))
        shape = json.loads(row[-1])
        yield {"type": "Feature", "properties": {"kind": props["kind"]}, "geometry": shape,
               "tippecanoe": {"layer": "works", "minzoom": WORKS_MIN_ZOOM, "maxzoom": POINT_MAX_ZOOM}}
        yield {"type": "Feature", "properties": props, "geometry": shape,
               "tippecanoe": {"layer": "works", "minzoom": POINT_MAX_ZOOM + 1, "maxzoom": MAX_ZOOM}}


def tippecanoe_args(source: Path, dest: Path) -> list[str]:
    attribution = f"{rules.DAMS['sources']['gdw']['attribution']}; {rules.WORKS['source']['attribution']}"
    return [
        "tippecanoe", "-o", str(dest), "--force", "-Z", str(MIN_ZOOM), "-z", str(MAX_ZOOM),
        "-n", "water", "-N", f"Water ({rules.DAMS['id']}, {rules.WORKS['id']})", "-A", attribution,
        "-r1", "--drop-densest-as-needed", "--extend-zooms-if-still-dropping", "--detect-shared-borders",
        "--simplification=4", "-P", "--quiet", str(source),
    ]


def build(name: str) -> dict:
    started = time.perf_counter()
    work = DATA / "work" / f"water-{name}.geojsons"
    work.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with work.open("w") as handle:
        for feature in features(name):
            handle.write(json.dumps(feature) + "\n")
            count += 1
    dest = DATA / "tiles" / f"water-{name}.pmtiles"
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(tippecanoe_args(work, dest), check=True)
    by_zoom: dict[int, dict] = {}
    for (z, _x, _y), data in pyramid.read_archive(dest):
        stat = by_zoom.setdefault(z, {"tiles": 0, "bytes": 0, "largest": 0})
        stat["tiles"] += 1
        stat["bytes"] += len(data)
        stat["largest"] = max(stat["largest"], len(data))
    record = {
        "archive": dest.name, "features_written": count, "bytes": dest.stat().st_size,
        "zooms": {str(z): by_zoom[z] for z in sorted(by_zoom)},
        "wall_seconds": round(time.perf_counter() - started, 1), "peak_memory_bytes": roads_seed.peak_memory_bytes(),
    }
    print(json.dumps(record))
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name")
    build(parser.parse_args().name)


if __name__ == "__main__":
    main()
