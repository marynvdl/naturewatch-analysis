#!/usr/bin/env python3
"""Draw the dam model over Esri World Imagery.

  python dams/render.py dam kruger osm:w187708468 [--zoom 15]
      One dam for the imagery check: reservoirs outlined blue, walls red, its point a yellow ring, stream and river
      lines of the window read in cyan. Written to data/dams/renders/dam-<id>.png.
  python dams/render.py map kruger --bbox W S E N --zoom 10 [--no-imagery]
      The proposed map look at a map zoom (512 px tiles, as the app): reservoirs filled in the layer blue, walls from
      zoom 10, and each dam's point while its point_max_zoom reaches the zoom. Written to data/dams/renders/.
  python dams/render.py tiles data/dams/tiles/water-kruger.pmtiles --bbox W S E N --zoom 10 [--no-imagery]
      The same look drawn from a v4 or v5 archive (task 02): each tile at the zoom read with tippecanoe-decode. Undated
      dams in the layer blue, dated ones orange, works grey. Written to data/dams/renders/tiles-<archive>-z<zoom>.png.
"""
from __future__ import annotations

import argparse
import importlib.util as _iu
import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "roads"))
sys.path.insert(0, str(HERE.parent / "tiles"))
_spec = _iu.spec_from_file_location("roads_render", HERE.parent / "roads" / "render.py")
roads_render = _iu.module_from_spec(_spec)
_spec.loader.exec_module(roads_render)
import seed as roads_seed  # noqa: E402

DATA = HERE.parent / "data" / "dams"
WATER = HERE.parent / "data" / "water"
roads_seed.DATA = WATER  # share the water imagery cache
BLUE = (49, 130, 189)  # the Dams layer colour, #3182bd


def connect():
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    return con


class Canvas:
    def __init__(self, bbox, zoom256: int, use_imagery: bool = True):
        self.bbox, self.zoom = bbox, zoom256
        west, south, east, north = bbox
        self.x0, self.y0 = roads_render.world_px(west, north, zoom256, 256)
        x1, y1 = roads_render.world_px(east, south, zoom256, 256)
        if use_imagery:
            self.image = roads_render.imagery(bbox, zoom256).convert("RGBA")
        else:
            self.image = Image.new("RGBA", (int(x1 - self.x0), int(y1 - self.y0)), (236, 236, 236, 255))
        self.layer = Image.new("RGBA", self.image.size, (0, 0, 0, 0))
        self.draw = ImageDraw.Draw(self.layer)

    def px(self, points):
        return [(x - self.x0, y - self.y0) for x, y in (roads_render.world_px(p[0], p[1], self.zoom, 256) for p in points)]

    def shape(self, geom, outline=None, fill=None, width=2):
        kind = geom.geom_type
        if kind.startswith("Multi") or kind == "GeometryCollection":
            for part in geom.geoms:
                self.shape(part, outline, fill, width)
        elif kind == "Polygon":
            self.draw.polygon(self.px(geom.exterior.coords), outline=outline, fill=fill, width=width if outline else 0)
            for ring in geom.interiors:
                self.draw.polygon(self.px(ring.coords), fill=(0, 0, 0, 0) if fill else None, outline=outline)
        elif kind == "LineString":
            self.draw.line(self.px(geom.coords), fill=outline or fill, width=width)
        elif kind == "Point":
            self.dot(geom.x, geom.y, 3, fill=outline or fill)

    def dot(self, lon, lat, radius, fill=None, outline=None, width=2):
        x, y = self.px([(lon, lat)])[0]
        self.draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=fill, outline=outline, width=width)

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.alpha_composite(self.image, self.layer).convert("RGB").save(path)
        return path


def shapes_in(con, name: str, where: str):
    from shapely import wkb

    rows = con.execute(f"SELECT role, dam_id, ST_AsWKB(geometry) FROM read_parquet('{DATA / 'model' / f'shapes-{name}.parquet'}') "
                       f"WHERE {where}").fetchall()
    return [(role, dam_id, wkb.loads(bytes(g))) for role, dam_id, g in rows]


def rivers_in(con, name: str, bbox):
    from shapely import wkb

    path = WATER / "basewater" / f"{name}.parquet"
    if not path.exists():
        return []
    west, south, east, north = bbox
    return [wkb.loads(bytes(g)) for (g,) in con.execute(
        f"SELECT ST_AsWKB(geometry) FROM read_parquet('{path}') WHERE subtype IN ('stream', 'river') "
        f"AND bbox.xmin <= {east} AND bbox.xmax >= {west} AND bbox.ymin <= {north} AND bbox.ymax >= {south}").fetchall()]


def render_dam(name: str, dam_id: str, zoom: int | None) -> Path:
    import math

    con = connect()
    shapes = shapes_in(con, name, f"dam_id = '{dam_id}'")
    point = con.execute(f"SELECT lon, lat FROM read_parquet('{DATA / 'model' / f'dams-{name}.parquet'}') "
                        f"WHERE dam_id = '{dam_id}'").fetchone()
    xs = [c for _, _, g in shapes for c in (g.bounds[0], g.bounds[2])] + [point[0]]
    ys = [c for _, _, g in shapes for c in (g.bounds[1], g.bounds[3])] + [point[1]]
    span = max(max(xs) - min(xs), max(ys) - min(ys), 0.004)
    pad = span * 0.3
    bbox = (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)
    if zoom is None:  # about 700 px across
        zoom = max(8, min(17, int(math.log2(700 * 360 / ((bbox[2] - bbox[0]) * 256)))))
    canvas = Canvas(bbox, zoom)
    for river in rivers_in(con, name, bbox):
        canvas.shape(river, outline=(0, 255, 255, 220), width=2)
    for role, _, geom in shapes:
        canvas.shape(geom, outline=(40, 90, 255, 255) if role == "reservoir" else (255, 40, 40, 255), width=3)
    canvas.dot(point[0], point[1], 7, outline=(255, 230, 0, 255), width=3)
    return canvas.save(DATA / "renders" / f"dam-{dam_id.replace(':', '-')}.png")


def render_map(name: str, bbox, map_zoom: int, use_imagery: bool, out: Path | None) -> Path:
    con = connect()
    west, south, east, north = bbox
    env = f"ST_Intersects(geometry, ST_MakeEnvelope({west}, {south}, {east}, {north}))"
    canvas = Canvas(bbox, map_zoom + 1, use_imagery)  # a 512 px map zoom z is the 256 px zoom z + 1
    for role, _, geom in shapes_in(con, name, env):
        if role == "reservoir":
            canvas.shape(geom, fill=(*BLUE, 191))
        elif role == "wall" and map_zoom >= 10:
            canvas.shape(geom, outline=(*BLUE, 255), width=2 if map_zoom < 13 else 4)
    for lon, lat in con.execute(
            f"SELECT lon, lat FROM read_parquet('{DATA / 'model' / f'dams-{name}.parquet'}') "
            f"WHERE point_max_zoom >= {map_zoom} AND lon BETWEEN {west} AND {east} AND lat BETWEEN {south} AND {north}").fetchall():
        canvas.dot(lon, lat, 1.5 * 2, fill=(*BLUE, 255))  # 1.5 px at the app's scale, drawn at 2x
    path = out or DATA / "renders" / f"map-{name}-z{map_zoom}.png"
    return canvas.save(path)


def tiles_in(archive: Path, bbox, zoom: int):
    """(layer, properties, shape) of every feature in the archive's tiles at `zoom` that meet bbox."""
    import json
    import math
    import subprocess

    from shapely.geometry import shape

    west, south, east, north = bbox

    def tile(lon, lat):
        n = 2 ** zoom
        y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
        return int((lon + 180) / 360 * n), int(y)

    x0, y0 = tile(west, north)
    x1, y1 = tile(east, south)
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            decoded = subprocess.run(["tippecanoe-decode", str(archive), str(zoom), str(x), str(y)],
                                     capture_output=True, text=True)
            if decoded.returncode or not decoded.stdout.strip():
                continue
            for layer in json.loads(decoded.stdout)["features"]:
                for feature in layer.get("features", []):
                    yield layer["properties"]["layer"], feature["properties"], shape(feature["geometry"])


def render_tiles(archive: Path, bbox, map_zoom: int, use_imagery: bool) -> Path:
    orange = (230, 120, 20)
    canvas = Canvas(bbox, map_zoom + 1, use_imagery)
    features = list(tiles_in(archive, bbox, map_zoom))
    for layer, props, geom in features:
        colour = orange if props.get("since") else BLUE
        if layer == "reservoirs":
            canvas.shape(geom, fill=(*colour, 191))
        elif layer == "works":
            canvas.shape(geom, outline=(120, 120, 120, 255), width=1)
    for layer, props, geom in features:
        if layer != "dams":
            continue
        colour = orange if props.get("since") else BLUE
        if geom.geom_type == "Point":
            canvas.dot(geom.x, geom.y, 1.5 * 2, fill=(*colour, 255))
        else:
            canvas.shape(geom, outline=(*colour, 255), width=2 if map_zoom < 13 else 4)
    return canvas.save(DATA / "renders" / f"tiles-{Path(archive).stem}-z{map_zoom}.png")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    d = sub.add_parser("dam")
    d.add_argument("name")
    d.add_argument("dam_id")
    d.add_argument("--zoom", type=int)
    m = sub.add_parser("map")
    m.add_argument("name")
    m.add_argument("--bbox", type=float, nargs=4, required=True)
    m.add_argument("--zoom", type=int, required=True)
    m.add_argument("--no-imagery", action="store_true")
    m.add_argument("--out", type=Path)
    t = sub.add_parser("tiles")
    t.add_argument("archive", type=Path)
    t.add_argument("--bbox", type=float, nargs=4, required=True)
    t.add_argument("--zoom", type=int, required=True)
    t.add_argument("--no-imagery", action="store_true")
    args = parser.parse_args()
    if args.command == "tiles":
        print(render_tiles(args.archive, tuple(args.bbox), args.zoom, not args.no_imagery))
    elif args.command == "dam":
        print(render_dam(args.name, args.dam_id, args.zoom))
    else:
        print(render_map(args.name, tuple(args.bbox), args.zoom, not args.no_imagery, args.out))


if __name__ == "__main__":
    main()
