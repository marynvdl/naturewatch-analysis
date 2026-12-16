#!/usr/bin/env python3
"""The slim v6 Water tiles (Dam Years task 02): one point per dam, reservoirs and walls with only the dam_id and what
the map filters on, and the water works as in v3. A click reads the rest from the Supabase `dams` table.

  python dams/tiles.py kruger      from data/dams/records/kruger/ and data/dams/merged/windows/, to data/dams/tiles/

Layers (cookbook/recipes/dam-records-v2.yaml `tiles`):
  dams        One point per dam from index.parquet, from MIN_ZOOM for a Global Dam Watch dam and from OSM_DOT_MIN_ZOOM for
              the rest, to its point_max_zoom: past it the reservoir is big enough to see. Walls from WALL_MIN_ZOOM.
  reservoirs  Every zoom.
  works       water/tiles.py's works features, a weir with `barrier: partial`.
Points, walls and reservoirs carry dam_id, since (when dated), barrier and named; a point and a reservoir also
area_km2 (the dam's and the reservoir's); a wall of a dam without a row also kind and source.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))


def _water(name: str):
    module = sys.modules.get(f"water_{name}")
    if module is None:
        spec = importlib.util.spec_from_file_location(f"water_{name}", ROOT / "water" / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[f"water_{name}"] = module
        spec.loader.exec_module(module)
    return module


def recipe() -> dict:
    import yaml

    return yaml.safe_load((ROOT / "cookbook" / "recipes" / "dam-records-v2.yaml").read_text())


RECIPE_JSON = ROOT / "cookbook" / "recipes" / "dam-records-v2.json"  # the Batch job's copy: no yaml in the image


def load_recipe() -> dict:
    if RECIPE_JSON.exists():
        return json.loads(RECIPE_JSON.read_text())
    return recipe()


RECIPE = load_recipe()
TILES = RECIPE["tiles"]
MIN_ZOOM, MAX_ZOOM = TILES["min_zoom"], TILES["max_zoom"]
OSM_DOT_MIN_ZOOM = TILES["layers"]["dams"]["osm_dot_min_zoom"]
WALL_MIN_ZOOM = TILES["layers"]["dams"]["wall_min_zoom"]
WORK_BARRIER = TILES["layers"]["works"]["barrier"]


def slim(row: dict) -> dict:
    props = {"dam_id": row["dam_id"], "barrier": row["barrier"], "named": bool(row["named"])}
    if row.get("since"):
        props["since"] = int(row["since"])
    return props


def point_features(con, index: str):
    """One point per dam from the merged index."""
    for row in rows(con, f"SELECT * FROM {index}"):
        props = slim(row)
        if row["area_km2"]:
            props["area_km2"] = round(float(row["area_km2"]), 4)
        minzoom = MIN_ZOOM if row["dam_id"].startswith("gdw:") else OSM_DOT_MIN_ZOOM
        yield {"type": "Feature", "properties": props, "geometry": {"type": "Point", "coordinates": [row["lon"], row["lat"]]},
               "tippecanoe": {"layer": "dams", "minzoom": minzoom, "maxzoom": max(row["point_max_zoom"], minzoom)}}


def shape_features(con, shapes: Path, index: str):
    """The reservoirs and walls of one block's shapes.parquet, with their dam's values from the index."""
    if not Path(shapes).exists():
        return
    for row in rows(con, f"""
            SELECT s.dam_id, s.role, s.source, ST_Area_Spheroid(s.geometry) / 1e6 AS area_km2, ST_AsGeoJSON(s.geometry) AS shape,
                   i.since, i.barrier, i.named
            FROM read_parquet('{shapes}') s JOIN {index} i USING (dam_id) WHERE s.role IN ('reservoir', 'wall')"""):
        props = slim(row)
        if row["role"] == "reservoir":
            props["area_km2"] = round(float(row["area_km2"]), 4)
            zooms = {"layer": "reservoirs", "minzoom": MIN_ZOOM, "maxzoom": MAX_ZOOM}
        else:
            if not row["named"]:
                props.update(kind="dam", source=row["source"])
            zooms = {"layer": "dams", "minzoom": WALL_MIN_ZOOM, "maxzoom": MAX_ZOOM}
        yield {"type": "Feature", "properties": props, "geometry": json.loads(row["shape"]), "tippecanoe": zooms}


def work_features(con, works: Path):
    """water/tiles.py's works features, with the barrier of a weir."""
    wtiles = _water("tiles")
    for feature in wtiles.features_from(None, works, con):
        kind = feature["properties"].get("kind")
        if kind in WORK_BARRIER:
            feature["properties"]["barrier"] = WORK_BARRIER[kind]
        yield feature


def rows(con, sql: str):
    cur = con.execute(sql)
    names = [c[0] for c in cur.description]
    while batch := cur.fetchmany(10_000):
        for r in batch:
            yield dict(zip(names, r))


def tippecanoe_args(source: Path, dest: Path) -> list[str]:
    water_rules = _water("rules")
    attribution = (f"{RECIPE['sources']['gdw']['attribution']}; {water_rules.WORKS['source']['attribution']}; "
                   "registers of South Africa (DWS), the United States (USACE NID) and Norway (NVE); Wikidata")
    return [
        "tippecanoe", "-o", str(dest), "--force", "-Z", str(MIN_ZOOM), "-z", str(MAX_ZOOM),
        "-n", "water", "-N", f"Water ({RECIPE['id']}, {water_rules.WORKS['id']})", "-A", attribution,
        "-r1", "--drop-densest-as-needed", "--extend-zooms-if-still-dropping", "--detect-shared-borders",
        "--simplification=4", "-P", "--quiet", str(source),
    ]


def build(name: str) -> dict:
    """A window's archive from its block records and a merged index that holds it."""
    import model  # dams/model.py

    started = time.perf_counter()
    con = model.connect()
    data = ROOT / "data" / "dams"
    index = f"read_parquet('{data / 'merged' / 'windows' / 'index.parquet'}')"
    block = data / "records" / name
    con.execute(f"CREATE TEMP TABLE idx AS SELECT * FROM {index} WHERE dam_id IN "
                f"(SELECT dam_id FROM read_parquet('{block / 'dams.parquet'}'))")
    work = data / "tiles" / f"water-{name}.geojsons"
    work.parent.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    works = ROOT / "data" / "water" / "features" / f"water-works-{name}.parquet"
    with work.open("w") as handle:
        for feature in [*point_features(con, "idx"), *shape_features(con, block / "shapes.parquet", "idx"),
                        *work_features(con, works)]:
            layer = feature["tippecanoe"]["layer"]
            counts[layer] = counts.get(layer, 0) + 1
            handle.write(json.dumps(feature) + "\n")
    dest = work.with_suffix(".pmtiles")
    subprocess.run(tippecanoe_args(work, dest), check=True)
    record = {"archive": str(dest), "features": counts, "bytes": dest.stat().st_size,
              "wall_seconds": round(time.perf_counter() - started, 1)}
    print(json.dumps(record))
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name")
    build(parser.parse_args().name)


if __name__ == "__main__":
    main()
