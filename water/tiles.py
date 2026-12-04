#!/usr/bin/env python3
"""The Water tiles, approved by the user on 2 December 2026 after the sample. The sample: one vector archive with three layers, from the window features (water/sprout.py features).

  python water/tiles.py orange      data/water/tiles/water-orange.pmtiles

dams        Each dam is a point to POINT_MAX_ZOOM, from MIN_ZOOM for Global Dam Watch and OSM_DAM_MIN_ZOOM for OpenStreetMap, carrying `source` and `name`, then its own shape with the card.
            An OpenStreetMap dam matched to a Global Dam Watch dam has no point of its own: the Global Dam Watch
            point stands for it, and its line carries only `gdw_id` once shapes show.
            Each Global Dam Watch card is drawn once (version 2). A dam with a Global Dam Watch reservoir is a dot
            with only `source`, and nothing after POINT_MAX_ZOOM. A dam without one puts its card on the nearest
            matched OpenStreetMap wall, or else on its point.
reservoirs  Polygons at every zoom, with `source` and `area_km2`, and the card after POINT_MAX_ZOOM. A Global Dam
            Watch reservoir carries its dam's card.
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
import rules  # noqa: E402  water/rules.py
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
    """The window's tile features, from water/sprout.py features."""
    yield from features_from(DATA / "features" / f"dams-{name}.parquet", DATA / "features" / f"water-works-{name}.parquet")


def features_from(dams: Path | None, works: Path | None, con=None):
    """GeoJSON features with a Tippecanoe layer and zoom range, from kept dams and works rows (DAM_COLUMNS, WORK_COLUMNS).
    A missing file is skipped."""
    if con is None:
        import duckdb

        con = duckdb.connect()
        con.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    if dams is not None and not Path(dams).exists():
        dams = None
    if works is not None and not Path(works).exists():
        works = None
    columns = [c for c in rules.DAM_COLUMNS]
    rows = con.execute(
        f"SELECT {', '.join(columns)}, ST_AsGeoJSON(geometry), ST_AsGeoJSON(ST_PointOnSurface(geometry)) FROM read_parquet('{dams}')"
    ).fetchall() if dams is not None else []
    for row in rows:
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
        shown = props.pop("shown", None)
        gdw = props["source"] == "gdw"
        card_wall = gdw and shown == "wall" and "osm_id" in props  # an OpenStreetMap wall with a Global Dam Watch card
        matched = not gdw and "gdw_id" in props
        if not matched and not card_wall:
            keys = ("source",) if shown == "reservoir" else ("source", "name")
            yield {"type": "Feature", "properties": {k: props[k] for k in keys if k in props}, "geometry": point,
                   "tippecanoe": {"layer": "dams", "minzoom": MIN_ZOOM if gdw else OSM_DAM_MIN_ZOOM, "maxzoom": POINT_MAX_ZOOM}}
        if gdw and not card_wall and shown in ("reservoir", "wall"):
            continue  # the card is on the reservoir or on a wall
        card = {"source": "osm", "gdw_id": props["gdw_id"]} if matched else props
        yield {"type": "Feature", "properties": card, "geometry": shape,
               "tippecanoe": {"layer": "dams", "minzoom": POINT_MAX_ZOOM + 1, "maxzoom": MAX_ZOOM}}
    if works is None:
        return
    columns = rules.WORK_COLUMNS
    for row in con.execute(f"SELECT {', '.join(columns)}, ST_AsGeoJSON(geometry) FROM read_parquet('{works}')").fetchall():
        props = clean(dict(zip(columns, row[: len(columns)])))
        shape = json.loads(row[-1])
        yield {"type": "Feature", "properties": {"kind": props["kind"]}, "geometry": shape,
               "tippecanoe": {"layer": "works", "minzoom": WORKS_MIN_ZOOM, "maxzoom": POINT_MAX_ZOOM}}
        yield {"type": "Feature", "properties": props, "geometry": shape,
               "tippecanoe": {"layer": "works", "minzoom": POINT_MAX_ZOOM + 1, "maxzoom": MAX_ZOOM}}


# ---- the global archive, block by block ------------------------------------------------

EMPTY_INFRA = ("(SELECT NULL::VARCHAR AS subtype, NULL::VARCHAR AS class, NULL::VARCHAR AS name, NULL::VARCHAR AS osm_id, "
               "NULL::MAP(VARCHAR, VARCHAR) AS source_tags, NULL::GEOMETRY AS geometry, false AS home WHERE false)")
EMPTY_WATER = ("(SELECT NULL::VARCHAR AS subtype, NULL::VARCHAR AS class, NULL::VARCHAR AS name, NULL::VARCHAR AS osm_id, "
               "NULL::MAP(VARCHAR, VARCHAR) AS source_tags, NULL::GEOMETRY AS geometry, true AS home, "
               "NULL::STRUCT(xmin DOUBLE, ymin DOUBLE, xmax DOUBLE, ymax DOUBLE) AS bbox WHERE false)")


def meets(bounds, pad: float = 0.0) -> str:
    west, south, east, north = bounds
    return (f"bbox.xmin <= {east + pad} AND bbox.xmax >= {west - pad} "
            f"AND bbox.ymin <= {north + pad} AND bbox.ymax >= {south - pad}")


def files(paths) -> str:
    return "[" + ", ".join(f"'{p}'" for p in paths) + "]"


def block_sources(con, block_bounds, infra_home: str | None, infra_other: list[str], water_home: str | None,
                  gdw: dict[str, str]) -> dict[str, str]:
    """Table expressions for one block's tile features, each with a boolean `home`.

    A row is home when it is stored in this block: an OpenStreetMap row in the block's own seed file, a Global Dam
    Watch row when its bbox centre is in the block. Only home rows are written, so each feature is written once.
    The neighbours' OpenStreetMap dams near the block, and the Global Dam Watch dams and reservoirs that the home
    rows reach, are read too, so the dam match and the reservoir test see across the block edge.
    Neighbour dams are read within twice the match distance of the home dams' reach: every wall matched to the same
    Global Dam Watch dam is then read, so each block chooses the same wall for its card.
    """
    dam_rule = rules.DAMS["dams"]["osm_dams"]
    pad = rules.MATCH_DEG
    centre, _ = roads_seed.centre_filter(block_bounds)
    infra_files = ([infra_home] if infra_home else []) + infra_other
    if infra_files:
        home = f"filename = '{infra_home}'" if infra_home else "false"
        is_dam = f"subtype = '{dam_rule['subtype']}' AND class IN ({rules.quoted(dam_rule['classes'])})"
        reach = block_bounds
        if infra_home:
            home_reach = con.execute(
                f"SELECT min(bbox.xmin), min(bbox.ymin), max(bbox.xmax), max(bbox.ymax) FROM read_parquet('{infra_home}') "
                f"WHERE {is_dam}").fetchone()
            if home_reach[0] is not None:
                reach = (min(reach[0], home_reach[0]), min(reach[1], home_reach[1]),
                         max(reach[2], home_reach[2]), max(reach[3], home_reach[3]))
        infra = (
            f"(SELECT * EXCLUDE (filename), {home} AS home FROM read_parquet({files(infra_files)}, filename = true) "
            f"WHERE subtype IN ('water', 'utility') AND ({home} OR ({is_dam} AND {meets(reach, 2 * pad)})))"
        )
    else:
        infra = EMPTY_INFRA
    water = f"(SELECT *, true AS home FROM read_parquet('{water_home}'))" if water_home else EMPTY_WATER
    west, south, east, north = block_bounds
    reach = con.execute(f"SELECT min(bbox.xmin), min(bbox.ymin), max(bbox.xmax), max(bbox.ymax) FROM {infra}").fetchone()
    if reach[0] is not None:
        west, south, east, north = min(west, reach[0]), min(south, reach[1]), max(east, reach[2]), max(north, reach[3])
    res_reach = con.execute(
        f"SELECT min(bbox.xmin), min(bbox.ymin), max(bbox.xmax), max(bbox.ymax) FROM {water} WHERE {rules.osm_reservoir_where()}"
    ).fetchone()
    res_where = f" OR {meets(res_reach)}" if res_reach[0] is not None else ""
    return {
        "infra": infra,
        "water": water,
        "gdw_dams": f"(SELECT *, ({centre}) AS home FROM read_parquet('{gdw['barriers']}') "
                    f"WHERE ({centre}) OR {meets((west, south, east, north), pad)})",
        "gdw_reservoirs": f"(SELECT *, ({centre}) AS home FROM read_parquet('{gdw['reservoirs']}') WHERE ({centre}){res_where})",
        "gdw_reservoir_ids": f"(SELECT {rules.GDW_CARD['gdw_id']} FROM read_parquet('{gdw['reservoirs']}'))",
        **({"natural_lakes": f"read_parquet('{gdw['lakes']}')"} if gdw.get("lakes") else {}),
    }


def write_block_features(con, sources: dict[str, str], dams: Path, works: Path) -> dict[str, int]:
    """The block's home dams and works rows, with their cards, as Parquet. Returns rows by layer."""
    dams_sql = rules.dams_query(sources["infra"], sources["water"], sources["gdw_dams"], sources["gdw_reservoirs"], home=True,
                                touch=False, gdw_reservoir_ids=sources.get("gdw_reservoir_ids"),
                                natural_lakes=sources.get("natural_lakes"))
    works_sql = rules.works_query(sources["infra"], sources["water"], home=True)
    out = {}
    for name, sql, dest in (("dams", dams_sql, dams), ("works", works_sql, works)):
        con.execute(f"COPY (SELECT * EXCLUDE (home) FROM ({sql}) WHERE home) TO '{dest}' (FORMAT parquet)")
        out[name] = int(con.execute(f"SELECT count(*) FROM read_parquet('{dest}')").fetchone()[0])
        if not out[name]:  # an empty COPY stores geometry as BLOB, which ST_AsGeoJSON cannot read
            dest.unlink()
    return out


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
