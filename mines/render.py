#!/usr/bin/env python3
"""Draw the mine sources over Esri World Imagery for a look.

  python mines/render.py check mpumalanga --bbox 29.1 -26.0 29.3 -25.85 --zoom 13 [--out path.png]
      every source's outlines from the window reads, in a small bbox.

Maus red, Tang and Werner yellow, Xu cyan. OpenStreetMap quarries magenta, mine waste orange, ash white, other
landfill green.
  python mines/render.py sample mpumalanga --zoom 8 [--bbox W S E N] [--year 2005] [--scale 2]
      the window's archive (data/mines/tiles/mines-<name>.pmtiles) as it holds the features at that zoom, in the
      placeholder colours below; with --year, only footprints undated or dated that year or earlier.

Imagery tiles are cached in data/mines/imagery/.
"""
from __future__ import annotations

import argparse
import importlib.util as _iu
import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "roads"))
sys.path.append(str(HERE))

_spec = _iu.spec_from_file_location("roads_render", HERE.parent / "roads" / "render.py")
roads_render = _iu.module_from_spec(_spec)
_spec.loader.exec_module(roads_render)
import rules  # noqa: E402
import seed as roads_seed  # noqa: E402

DATA = HERE.parent / "data" / "mines"
roads_seed.DATA = DATA  # the imagery cache sits under data/mines/

COLOURS = {"maus": (255, 40, 40), "tang": (255, 235, 0), "xu": (0, 255, 255), "osm_quarry": (255, 0, 255),
           "osm_mine_waste": (255, 150, 0), "osm_ash": (255, 255, 255), "osm_landfill": (0, 220, 90)}


def features(name: str, bbox):
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    env = "ST_MakeEnvelope({}, {}, {}, {})".format(*bbox)
    out = []
    landuse = f"read_parquet('{DATA / 'landuse' / f'{name}.parquet'}')"
    for group, wkb in con.execute(
        f"SELECT osm_group, ST_AsWKB(geometry) FROM ({rules.osm_query(landuse)}) WHERE ST_Intersects(geometry, {env})"
    ).fetchall():
        out.append((COLOURS[f"osm_{group}"], wkb, 3))
    for source in ("maus", "tang", "xu"):
        out += [(COLOURS[source], wkb, 2) for (wkb,) in con.execute(
            f"SELECT ST_AsWKB(geometry) FROM read_parquet('{DATA / 'windows' / f'{source}-{name}.parquet'}') "
            f"WHERE ST_Intersects(geometry, {env})"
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

    def rings(geometry):
        if geometry.GetGeometryName().startswith("MULTI"):
            for i in range(geometry.GetGeometryCount()):
                yield from rings(geometry.GetGeometryRef(i))
        else:
            for i in range(geometry.GetGeometryCount()):
                yield geometry.GetGeometryRef(i).GetPoints()

    for colour, wkb, width in features(name, bbox):
        for points in rings(ogr.CreateGeometryFromWkb(bytes(wkb))):
            if len(points) > 1:
                draw.line(px(points), fill=(*colour, 255), width=width)
    base.alpha_composite(layer)
    return base


# Placeholder colours, one ochre hue by shade: satellite footprints darkest, then quarries, mine waste, and greys for
# ash and other landfill. Task 04 in naturewatch-app chooses the map colours.
SAMPLE = {("tang", "mine"): (120, 60, 10), ("xu", "mine"): (120, 60, 10), ("osm", "quarry"): (180, 95, 20),
          ("osm", "mine_waste"): (225, 150, 60), ("osm", "ash"): (110, 110, 110), ("osm", "landfill"): (170, 160, 140)}


def sample(name: str, zoom: int, bbox, scale: int, year: int | None) -> Image.Image:
    import json
    import subprocess

    archive = DATA / "tiles" / f"mines-{name}.pmtiles"
    west, south, east, north = bbox
    base = roads_render.imagery(bbox, zoom).convert("RGBA")
    x0, y0 = roads_render.world_px(west, north, zoom, 256)
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    def px(points):
        return [(x - x0, y - y0) for x, y in (roads_render.world_px(p[0], p[1], zoom, 256) for p in points)]

    out = subprocess.run(
        ["ogr2ogr", "-f", "GeoJSONSeq", "/vsistdout/", str(archive), "-oo", f"ZOOM_LEVEL={zoom}",
         "-t_srs", "EPSG:4326", "-spat_srs", "EPSG:4326", "-spat", *map(str, bbox), "mines"],
        check=True, capture_output=True, text=True).stdout
    for line in out.splitlines():
        feature = json.loads(line)
        props, geometry = feature["properties"], feature["geometry"]
        if year is not None and props.get("since") and props["since"] > year:
            continue
        colour = SAMPLE[(props["source"], props["kind"])]
        if geometry["type"] == "Point":
            x, y = px([geometry["coordinates"]])[0]
            draw.ellipse((x - 1.5, y - 1.5, x + 1.5, y + 1.5), fill=(*colour, 255))
            continue
        parts = geometry["coordinates"] if geometry["type"].startswith("Multi") else [geometry["coordinates"]]
        for part in parts:
            for ring in part:
                draw.polygon(px(ring), fill=(*colour, 255))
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
    t.add_argument("--year", type=int)
    t.add_argument("--scale", type=int, default=1)
    t.add_argument("--out")
    args = p.parse_args()
    if args.cmd == "sample":
        import yaml

        bbox = args.bbox or {b["name"]: b for b in yaml.safe_load((HERE / "boxes.yaml").read_text())["boxes"]}[args.name]["bounds"]
        suffix = f"-{args.year}" if args.year else ""
        out = Path(args.out) if args.out else DATA / "renders" / f"sample-{args.name}-z{args.zoom}{suffix}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        sample(args.name, args.zoom, bbox, args.scale, args.year).convert("RGB").save(out)
        print(out)
        return
    out = Path(args.out) if args.out else DATA / "renders" / f"check-{args.name}-{'_'.join(map(str, args.bbox))}-z{args.zoom}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    check(args.name, args.bbox, args.zoom).convert("RGB").save(out)
    print(out)


if __name__ == "__main__":
    main()
