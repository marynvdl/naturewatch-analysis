#!/usr/bin/env python3
"""Draw the water sample over Esri World Imagery for a look.

  python water/render.py check orange --bbox 25.44 -30.66 25.58 -30.58 --zoom 14 [--out path.png]
      Global Dam Watch and OpenStreetMap water features from the window reads, in a small bbox.

Global Dam Watch: reservoirs outlined in cyan, dams as white rings.
OpenStreetMap: reservoirs outlined in blue, dams red, weirs orange, canals yellow, ditches and drains
light yellow, pipelines magenta, wastewater ponds brown, covered reservoirs and water towers green.
  python water/render.py sample orange --zoom 8 [--bbox W S E N] [--scale 2]
      the window's archive (data/water/tiles/water-<name>.pmtiles) as it holds the features at that zoom, read
      through GDAL's PMTiles driver, in the placeholder colours below.

Imagery tiles are cached in data/water/imagery/.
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

DATA = HERE.parent / "data" / "water"
roads_seed.DATA = DATA  # the imagery cache sits under data/water/

GDW_RESERVOIR = (0, 255, 255)
GDW_DAM = (255, 255, 255)
OSM = {
    ("reservoir", "reservoir"): (40, 90, 255), ("dam", None): (255, 40, 40), ("weir", None): (255, 150, 0),
    ("canal", "canal"): (255, 235, 0), ("canal", "ditch"): (255, 250, 160), ("canal", "drain"): (255, 250, 160),
    ("pipeline", None): (255, 0, 255), ("wastewater", None): (150, 90, 40), ("water", "wastewater"): (150, 90, 40),
    ("reservoir_covered", None): (0, 220, 90), ("water_tower", None): (0, 220, 90),
}


def features(name: str, bbox):
    """(colour, wkb, width) for every feature to draw, Global Dam Watch last so it sits on top."""
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    west, south, east, north = bbox
    meets = f"bbox.xmin <= {east} AND bbox.xmax >= {west} AND bbox.ymin <= {north} AND bbox.ymax >= {south}"
    env = f"ST_MakeEnvelope({west}, {south}, {east}, {north})"
    out = []
    for subtype, cls, wkb in con.execute(
        f"SELECT subtype, class, ST_AsWKB(geometry) FROM read_parquet('{DATA / 'basewater' / (name + '.parquet')}') "
        f"WHERE {meets} AND (subtype IN ('reservoir', 'canal', 'wastewater') OR class = 'wastewater')"
    ).fetchall():
        colour = OSM.get((subtype, cls)) or OSM.get((subtype, None))
        if colour:
            out.append((colour, wkb, 2))
    for cls, wkb in con.execute(
        f"SELECT class, ST_AsWKB(geometry) FROM read_parquet('{DATA / 'infra' / (name + '.parquet')}') WHERE {meets}"
    ).fetchall():
        colour = OSM.get((cls, None))
        if colour:
            out.append((colour, wkb, 3))
    for part, colour in (("reservoirs", GDW_RESERVOIR), ("barriers", GDW_DAM)):
        out += [(colour, wkb, 2) for (wkb,) in con.execute(
            f"SELECT ST_AsWKB(Shape::GEOMETRY) FROM read_parquet('{DATA / 'gdw' / f'{name}-{part}.parquet'}') "
            f"WHERE ST_Intersects(Shape::GEOMETRY, {env})"
        ).fetchall()]
    return out


def check(name: str, bbox, zoom: int) -> Image.Image:
    from osgeo import ogr

    west, south, east, north = bbox
    base = roads_render.imagery(bbox, zoom).convert("RGBA")
    x0, y0 = roads_render.world_px(west, north, zoom, 256)
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    def px(points):
        return [(x - x0, y - y0) for x, y in (roads_render.world_px(p[0], p[1], zoom, 256) for p in points)]

    def parts(geometry):
        kind = geometry.GetGeometryName()
        if kind.startswith("MULTI"):
            for i in range(geometry.GetGeometryCount()):
                yield from parts(geometry.GetGeometryRef(i))
        elif kind == "POLYGON":
            for i in range(geometry.GetGeometryCount()):
                yield "line", geometry.GetGeometryRef(i).GetPoints()
        elif kind == "LINESTRING":
            yield "line", geometry.GetPoints()
        elif kind == "POINT":
            yield "point", geometry.GetPoints()

    for colour, wkb, width in features(name, bbox):
        for kind, points in parts(ogr.CreateGeometryFromWkb(bytes(wkb))):
            if kind == "point":
                x, y = px(points)[0]
                ring = 8 if colour == GDW_DAM else 4
                draw.ellipse((x - ring, y - ring, x + ring, y + ring), outline=(*colour, 255), width=2)
            elif len(points) > 1:
                draw.line(px(points), fill=(*colour, 255), width=width)
    base.alpha_composite(layer)
    return base


# Placeholder colours for the sample, few hues told apart by shade: blues for dams and reservoirs, cyan and teal for
# water works, a grey brown for wastewater. Task 04 in naturewatch-app chooses the map colours.
SAMPLE = {
    ("reservoirs", "gdw"): (30, 90, 200), ("reservoirs", "osm"): (90, 150, 240),
    ("dams", "gdw"): (10, 30, 90), ("dams", "osm"): (40, 70, 150),
    ("works", "canal"): (0, 200, 230), ("works", "weir"): (0, 120, 140), ("works", "pipeline"): (80, 160, 150),
    ("works", "wastewater"): (140, 120, 90),
}


def sample(name: str, zoom: int, bbox, scale: int) -> Image.Image:
    import json
    import subprocess

    archive = DATA / "tiles" / f"water-{name}.pmtiles"
    west, south, east, north = bbox
    base = roads_render.imagery(bbox, zoom).convert("RGBA")
    x0, y0 = roads_render.world_px(west, north, zoom, 256)
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    def px(points):
        return [(x - x0, y - y0) for x, y in (roads_render.world_px(p[0], p[1], zoom, 256) for p in points)]

    def polys(geometry):
        coords = geometry["coordinates"]
        return coords if geometry["type"].startswith("Multi") else [coords]

    for layer_name in ("reservoirs", "works", "dams"):
        out = subprocess.run(
            ["ogr2ogr", "-f", "GeoJSONSeq", "/vsistdout/", str(archive), "-oo", f"ZOOM_LEVEL={zoom}",
             "-t_srs", "EPSG:4326", "-spat_srs", "EPSG:4326", "-spat", *map(str, bbox), layer_name],
            check=True, capture_output=True, text=True).stdout
        for line in out.splitlines():
            feature = json.loads(line)
            props, geometry = feature["properties"], feature["geometry"]
            key = props.get("kind") if layer_name == "works" else props.get("source")
            colour = SAMPLE[(layer_name, key)]
            kind = geometry["type"].replace("Multi", "")
            for part in polys(geometry):
                if kind == "Point":
                    x, y = px([part])[0]
                    r = 3 if zoom < 10 else 5
                    draw.ellipse((x - r, y - r, x + r, y + r), fill=(*colour, 255))
                elif kind == "LineString":
                    draw.line(px(part), fill=(*colour, 255), width=2 if layer_name == "works" else 4)
                else:
                    for ring in part:
                        draw.polygon(px(ring), fill=(*colour, 170))
    base.alpha_composite(layer)
    if scale > 1:
        base = base.resize((base.width * scale, base.height * scale), Image.NEAREST)
    return base


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("name")
    c.add_argument("--bbox", nargs=4, type=float, required=True)
    c.add_argument("--zoom", type=int, required=True)
    c.add_argument("--out")
    t = sub.add_parser("sample")
    t.add_argument("name")
    t.add_argument("--zoom", type=int, required=True)
    t.add_argument("--bbox", nargs=4, type=float)
    t.add_argument("--scale", type=int, default=1)
    t.add_argument("--out")
    args = p.parse_args()
    if args.cmd == "sample":
        import yaml

        bbox = args.bbox or {b["name"]: b for b in yaml.safe_load((HERE / "boxes.yaml").read_text())["boxes"]}[args.name]["bounds"]
        out = Path(args.out) if args.out else DATA / "renders" / f"sample-{args.name}-z{args.zoom}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        sample(args.name, args.zoom, bbox, args.scale).convert("RGB").save(out)
        print(out)
        return
    out = Path(args.out) if args.out else DATA / "renders" / f"check-{args.name}-{'_'.join(map(str, args.bbox))}-z{args.zoom}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    check(args.name, args.bbox, args.zoom).convert("RGB").save(out)
    print(out)


if __name__ == "__main__":
    main()
