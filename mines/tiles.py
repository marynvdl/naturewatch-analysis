#!/usr/bin/env python3
"""The Mines tiles: one vector archive, layer `mines`, from the window features (mines/sprout.py features).

  python mines/tiles.py mpumalanga      data/mines/tiles/mines-mpumalanga.pmtiles

The global archive is built from the seed blocks by `python mines/batch.py submit tiles`, with features_from.

Every footprint is a point to POINT_MAX_ZOOM, drawn as a dot, then its polygon; both carry `source`, `kind` and `since`
for the year filter. From CARD_MIN_ZOOM the polygon also carries the card: name, operator, resource and area, where
the source has them. The user approved these on 5 December 2026, after the sample.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "roads"))
sys.path.insert(0, str(ROOT / "tiles"))

sys.path.append(str(HERE))

import pyramid  # noqa: E402
import rules  # noqa: E402  mines/rules.py
import seed as roads_seed  # noqa: E402

DATA = ROOT / "data" / "mines"
MIN_ZOOM = rules.TILES["min_zoom"]
MAX_ZOOM = rules.TILES["max_zoom"]
POINT_MAX_ZOOM = rules.TILES["layers"]["mines"]["point_max_zoom"]
CARD_MIN_ZOOM = rules.TILES["layers"]["mines"]["card_min_zoom"]
ALWAYS = ("source", "kind", "since")
CARD = rules.CARD
ATTRIBUTION = "; ".join(s["attribution"] for s in rules.RECIPE["sources"].values())


def clean(props: dict) -> dict:
    return {k: v for k, v in props.items() if v is not None and v != ""}


def connect():
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    return con


def features_from(path: Path | str, con):
    """The three features of each row of a seed block or window file: a dot, the shape, and the shape with the card."""
    columns = ALWAYS + CARD
    for row in con.execute(
        f"SELECT {', '.join(columns)}, ST_AsGeoJSON(geometry), ST_AsGeoJSON(ST_PointOnSurface(geometry)) FROM read_parquet('{path}')"
    ).fetchall():
        props = clean(dict(zip(columns, row[:-2])))
        shape, point = json.loads(row[-2]), json.loads(row[-1])
        always = {k: props[k] for k in ALWAYS if k in props}
        yield {"type": "Feature", "properties": always, "geometry": point,
               "tippecanoe": {"layer": "mines", "minzoom": MIN_ZOOM, "maxzoom": POINT_MAX_ZOOM}}
        yield {"type": "Feature", "properties": always, "geometry": shape,
               "tippecanoe": {"layer": "mines", "minzoom": POINT_MAX_ZOOM + 1, "maxzoom": CARD_MIN_ZOOM - 1}}
        yield {"type": "Feature", "properties": props, "geometry": shape,
               "tippecanoe": {"layer": "mines", "minzoom": CARD_MIN_ZOOM, "maxzoom": MAX_ZOOM}}


def features(name: str):
    yield from features_from(DATA / "features" / f"{name}.parquet", connect())


def tippecanoe_args(source: Path, dest: Path) -> list[str]:
    return [
        "tippecanoe", "-o", str(dest), "--force", "-Z", str(MIN_ZOOM), "-z", str(MAX_ZOOM),
        "-n", "mines", "-N", "Mines (mines)", "-A", ATTRIBUTION,
        "--drop-densest-as-needed", "--extend-zooms-if-still-dropping", "--detect-shared-borders",
        "--simplification=4", "-P", "--quiet", str(source),
    ]


def build(name: str) -> dict:
    started = time.perf_counter()
    work = DATA / "work" / f"mines-{name}.geojsons"
    work.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with work.open("w") as handle:
        for feature in features(name):
            handle.write(json.dumps(feature) + "\n")
            count += 1
    dest = DATA / "tiles" / f"mines-{name}.pmtiles"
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
