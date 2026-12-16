#!/usr/bin/env python3
"""The Dam Years dam model on the window features: one `dam_id` per dam, reservoir first, one point per dam, and the
barrier signals. Task 01 of the Dam Years parcel (naturewatch-app docs/parcels/dam-years.md).

  python dams/model.py kruger     data/dams/model/{shapes,dams}-kruger.parquet and a JSON summary
  python dams/model.py za         from data/dams/features/dams-za.parquet (dams/features.py za)

Input: the v3 dam features (water/rules.py dams_query, DAM_COLUMNS with `shown`), from data/water/features/ for the
windows. Nothing in water/ is changed.

dam_id   A Global Dam Watch dam is gdw:<GDW_ID>. An OpenStreetMap reservoir is gdw:<id> when a wall matched to that
         Global Dam Watch dam touches it, else osm:<osm_id>. A wall takes the id of the largest reservoir it touches,
         else gdw:<id> when it is matched, else osm:<osm_id>. So every wall of a reservoir (saddle dams) shares its id.
point    One per dam: the pole of inaccessibility of its largest reservoir, else the middle of its longest wall, else
         the Global Dam Watch point. `point_max_zoom` is the last map zoom (512 px tiles) at which the reservoir is
         under POINT_PX pixels across (the side of a square of its area), so the point stands in for it there.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "roads"))
sys.path.append(str(HERE.parent / "water"))

import seed as roads_seed  # noqa: E402  roads/seed.py

DATA = HERE.parent / "data" / "dams"
WATER = HERE.parent / "data" / "water"
TOUCH_DEG = 0.0001  # water/rules.py TOUCH_DEG: a wall touches water within about 10 m
POINT_PX = 4  # a reservoir narrower than this on screen is drawn as its point too
MAX_ZOOM = 13  # the archive's top zoom; the map enlarges it beyond
EARTH_M = 40075016.686


def metres_per_px(zoom: float, lat: float) -> float:
    """Ground metres per screen pixel at a map zoom (512 px tiles, as Mapbox GL draws vector tiles)."""
    return EARTH_M * math.cos(math.radians(lat)) / (512 * 2 ** zoom)


def point_max_zoom(area_km2: float | None, lat: float, floor: int = 9) -> int:
    """The last zoom at which a reservoir of this area is under POINT_PX pixels across: at least `floor` (dots are
    drawn for every dam to there), MAX_ZOOM when it stays small. A dam without a reservoir keeps its point to MAX_ZOOM."""
    if not area_km2:
        return MAX_ZOOM
    side_m = math.sqrt(area_km2) * 1000
    for zoom in range(floor + 1, MAX_ZOOM + 1):
        if side_m / metres_per_px(zoom, lat) >= POINT_PX:
            return zoom - 1
    return MAX_ZOOM


def area_threshold_km2(zoom: int, lat: float = 0.0) -> float:
    """The reservoir area under which its point is still drawn at this zoom."""
    return (POINT_PX * metres_per_px(zoom, lat)) ** 2 / 1e6


PLACED_RANK = {"reservoir": 0, "wall": 1, "gdw_point": 2}


def dam_points(rows) -> list[dict]:
    """One record per dam from its shapes, given as (dam_id, role, wkb, area_km2, length_m): the counts, the total
    reservoir area, and one point. The point is the largest reservoir's pole of inaccessibility, else the longest
    wall's middle, else the Global Dam Watch point. `size` (the area, else the length) lets a merge of the same dam
    from two blocks keep the better point."""
    import shapely.ops
    from shapely import wkb as swkb

    dams: dict[str, dict] = {}
    for dam_id, role, geom, area, length in rows:
        d = dams.setdefault(dam_id, {"dam_id": dam_id, "reservoirs": 0, "walls": 0, "points": 0, "area_km2": 0.0,
                                     "_res": None, "_wall": None, "_pt": None})
        g = swkb.loads(bytes(geom))
        if role == "reservoir":
            d["reservoirs"] += 1
            d["area_km2"] += area or 0
            if d["_res"] is None or (area or 0) > d["_res"][0]:
                d["_res"] = (area or 0, g)
        elif role == "wall":
            d["walls"] += 1
            if d["_wall"] is None or (length or 0) > d["_wall"][0]:
                d["_wall"] = (length or 0, g)
        else:
            d["points"] += 1
            d["_pt"] = g
    records = []
    for d in dams.values():
        if d["_res"] is not None:
            shape = d["_res"][1]
            polys = [p for p in getattr(shape, "geoms", [shape]) if p.geom_type == "Polygon" and not p.is_empty]
            if polys:
                poly = max(polys, key=lambda p: p.area)
                tolerance = max(math.sqrt(poly.area) / 200, 1e-6)
                point = shapely.ops.polylabel(poly, tolerance)
            else:
                point = shape.representative_point()
            placed, size = "reservoir", d["_res"][0]
        elif d["_wall"] is not None:
            wall = d["_wall"][1]  # mostly a line; some walls are mapped as an area or a node
            if wall.geom_type == "MultiLineString":
                wall = max(wall.geoms, key=lambda p: p.length)
            point = wall.interpolate(0.5, normalized=True) if wall.geom_type == "LineString" else wall.representative_point()
            placed, size = "wall", d["_wall"][0]
        else:
            point, placed, size = d["_pt"], "gdw_point", 0.0
        area = round(d["area_km2"], 4) if d["reservoirs"] else None
        records.append({
            "dam_id": d["dam_id"], "reservoirs": d["reservoirs"], "walls": d["walls"], "gdw_point": d["points"] > 0,
            "area_km2": area, "placed": placed, "size": size, "lon": point.x, "lat": point.y,
            "point_max_zoom": point_max_zoom(area, point.y),
        })
    return records


def features_path(name: str) -> Path:
    if name == "za":
        return DATA / "features" / "dams-za.parquet"
    return WATER / "features" / f"dams-{name}.parquet"


def connect():
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    return con


def ids_query(features: str) -> str:
    """Every shape of the features with its dam_id and role: reservoir, wall or point.

    `features` is a table expression with the v3 dam columns. Global Dam Watch rows have `gdw_id`; an OpenStreetMap
    wall has `osm_id` and, when matched, `gdw_id`; the wall that carries a Global Dam Watch card is a gdw row with osm_id.
    """
    return f"""
        WITH f AS (SELECT row_number() OVER () AS row_id, * FROM {features}),
        res AS (
            SELECT row_id, source, gdw_id, osm_id, name, geometry, ST_Area_Spheroid(geometry) / 1e6 AS area
            FROM f WHERE kind = 'reservoir'
        ),
        wall AS (
            SELECT row_id, source, gdw_id, osm_id, name, geometry FROM f WHERE kind = 'dam' AND osm_id IS NOT NULL
        ),
        gpt AS (SELECT row_id, gdw_id, name, geometry FROM f WHERE kind = 'dam' AND source = 'gdw' AND osm_id IS NULL),
        touch AS (
            SELECT w.row_id AS wall_row, r.row_id AS res_row, r.area, r.source AS res_source, r.gdw_id AS res_gdw,
                   r.osm_id AS res_osm, w.gdw_id AS wall_gdw
            FROM wall w JOIN res r ON ST_DWithin(w.geometry, r.geometry, {TOUCH_DEG})
        ),
        -- the largest reservoir each wall touches
        wall_res AS (
            SELECT * FROM (
                SELECT *, row_number() OVER (PARTITION BY wall_row ORDER BY area DESC, res_row) AS n FROM touch
            ) WHERE n = 1
        ),
        -- an OpenStreetMap reservoir whose wall is matched to a Global Dam Watch dam takes that dam's id
        res_gdw AS (
            SELECT res_row, min(wall_gdw) AS gdw_id, count(DISTINCT wall_gdw) AS gdw_count
            FROM wall_res WHERE res_source = 'osm' AND wall_gdw IS NOT NULL GROUP BY res_row
        ),
        res_id AS (
            SELECT r.row_id, CASE WHEN r.source = 'gdw' THEN 'gdw:' || r.gdw_id
                                  WHEN g.gdw_id IS NOT NULL THEN 'gdw:' || g.gdw_id
                                  ELSE 'osm:' || r.osm_id END AS dam_id,
                   coalesce(g.gdw_count, 0) AS gdw_count
            FROM res r LEFT JOIN res_gdw g ON g.res_row = r.row_id
        ),
        wall_id AS (
            SELECT w.row_id, coalesce(ri.dam_id, CASE WHEN w.gdw_id IS NOT NULL THEN 'gdw:' || w.gdw_id END,
                                      'osm:' || w.osm_id) AS dam_id,
                   (SELECT count(*) FROM touch t WHERE t.wall_row = w.row_id) AS reservoirs_touched
            FROM wall w LEFT JOIN wall_res wr ON wr.wall_row = w.row_id LEFT JOIN res_id ri ON ri.row_id = wr.res_row
        )
        SELECT f.*, 'reservoir' AS role, ri.dam_id, NULL::BIGINT AS reservoirs_touched, ri.gdw_count
        FROM f JOIN res_id ri USING (row_id)
        UNION ALL BY NAME
        SELECT f.*, 'wall' AS role, wi.dam_id, wi.reservoirs_touched, NULL::BIGINT AS gdw_count
        FROM f JOIN wall_id wi USING (row_id)
        UNION ALL BY NAME
        SELECT f.*, 'point' AS role, 'gdw:' || f.gdw_id AS dam_id, NULL::BIGINT AS reservoirs_touched, NULL::BIGINT AS gdw_count
        FROM f JOIN gpt USING (row_id)
    """


def build(name: str) -> dict:
    """Shapes with dam_id, and one row per dam with its point and counts."""
    con = connect()
    out = DATA / "model"
    out.mkdir(parents=True, exist_ok=True)
    shapes = out / f"shapes-{name}.parquet"
    con.execute(f"COPY ({ids_query(f'read_parquet({chr(39)}{features_path(name)}{chr(39)})')}) "
                f"TO '{shapes}' (FORMAT parquet, COMPRESSION zstd)")
    # One point per dam: the largest reservoir's pole of inaccessibility, else the longest wall's middle, else the
    # Global Dam Watch point.
    rows = con.execute(f"""
        SELECT dam_id, role, ST_AsWKB(geometry), ST_Area_Spheroid(geometry) / 1e6, ST_Length_Spheroid(geometry)
        FROM read_parquet('{shapes}')
    """).fetchall()
    records = dam_points(rows)
    dams_path = out / f"dams-{name}.parquet"
    lines = out / f"dams-{name}.jsonl"
    lines.write_text("".join(json.dumps(r) + "\n" for r in records))
    con.execute(f"COPY (SELECT * FROM read_json('{lines}', format = 'newline_delimited')) TO '{dams_path}' (FORMAT parquet)")
    lines.unlink()
    return summary(con, name, shapes, dams_path)


def summary(con, name: str, shapes: Path, dams_path: Path) -> dict:
    s, d = f"read_parquet('{shapes}')", f"read_parquet('{dams_path}')"
    one = lambda sql: con.execute(sql).fetchone()[0]  # noqa: E731
    result = {
        "window": name,
        "shapes": dict(con.execute(f"SELECT role, count(*) FROM {s} GROUP BY 1 ORDER BY 1").fetchall()),
        "dams": one(f"SELECT count(*) FROM {d}"),
        "dams_by_id_source": dict(con.execute(f"SELECT split_part(dam_id, ':', 1), count(*) FROM {d} GROUP BY 1").fetchall()),
        "point_placed": dict(con.execute(f"SELECT placed, count(*) FROM {d} GROUP BY 1 ORDER BY 1").fetchall()),
        "odd": {
            "walls_touching_2plus_reservoirs": one(f"SELECT count(*) FROM {s} WHERE role = 'wall' AND reservoirs_touched >= 2"),
            "reservoirs_with_2plus_walls": one(f"SELECT count(*) FROM {d} WHERE reservoirs = 1 AND walls >= 2"),
            "dams_with_2plus_reservoirs": one(f"SELECT count(*) FROM {d} WHERE reservoirs >= 2"),
            "osm_reservoirs_between_2plus_gdw_dams": one(f"SELECT count(*) FROM {s} WHERE gdw_count >= 2"),
            "walls_without_reservoir": one(f"SELECT count(*) FROM {d} WHERE reservoirs = 0 AND walls > 0"),
            "reservoirs_without_wall": one(f"SELECT count(*) FROM {d} WHERE reservoirs > 0 AND walls = 0 AND NOT gdw_point"),
            "gdw_point_only": one(f"SELECT count(*) FROM {d} WHERE reservoirs = 0 AND walls = 0"),
        },
        "point_max_zoom": dict(con.execute(f"SELECT point_max_zoom, count(*) FROM {d} GROUP BY 1 ORDER BY 1").fetchall()),
        "peak_memory_bytes": roads_seed.peak_memory_bytes(),
    }
    (DATA / "model" / f"summary-{name}.json").write_text(json.dumps(result, indent=1))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name")
    print(json.dumps(build(parser.parse_args().name), indent=1))


if __name__ == "__main__":
    main()
