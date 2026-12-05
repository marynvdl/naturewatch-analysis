#!/usr/bin/env python3
"""Draw the railways sample over Esri World Imagery for a look.

  python railways/render.py check gauteng --bbox 28.60 -25.05 28.80 -24.90 --zoom 14
      every rail segment of the window's raw read in a small bbox, coloured by status.
  python railways/render.py sample gauteng --rail data/railways/tiles/railways-gauteng.pmtiles --zoom 8 [--bbox W S E N]
      the railways archive at a zoom, over the published roads archive in grey, over imagery.
      --rail may be the public https URL, read by Range requests.

Working red, disused orange, abandoned yellow, left out cyan, tunnel parts magenta.
Imagery tiles are cached in data/railways/imagery/.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "roads"))
sys.path.insert(0, str(HERE.parent / "tiles"))
sys.path.append(str(HERE))

import importlib.util as _iu  # noqa: E402
_spec = _iu.spec_from_file_location("roads_render", HERE.parent / "roads" / "render.py")
roads_render = _iu.module_from_spec(_spec)
_spec.loader.exec_module(roads_render)
import seed as roads_seed  # noqa: E402
import rules  # noqa: E402

DATA = HERE.parent / "data" / "railways"
roads_seed.DATA = DATA  # the imagery cache sits under data/railways/
STATUS_COLOURS = {rules.WORKING: (255, 40, 40), rules.DISUSED: (255, 150, 0), rules.ABANDONED: (255, 240, 0), 0: (0, 255, 255)}
TUNNEL = (255, 0, 255)


def check(name: str, bbox, zoom: int) -> Image.Image:
    import duckdb
    from osgeo import ogr

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    west, south, east, north = bbox
    meets = f"bbox.xmin <= {east} AND bbox.xmax >= {west} AND bbox.ymin <= {north} AND bbox.ymax >= {south}"
    src = f"read_parquet('{DATA / 'raw' / (name + '.parquet')}')"
    segments = con.execute(f"SELECT class, rail_flags, ST_AsWKB(geometry) FROM {src} WHERE {meets}").fetchall()
    tunnels = con.execute(
        f"""
        SELECT ST_AsWKB(CASE WHEN f."between" IS NULL THEN geometry
                             ELSE ST_LineSubstring(geometry, f."between"[1], f."between"[2]) END)
        FROM (SELECT geometry, unnest(rail_flags) AS f FROM {src} WHERE {meets})
        WHERE list_contains(f."values", 'is_tunnel')
        """
    ).fetchall()

    base = roads_render.imagery(bbox, zoom).convert("RGBA")
    x0, y0 = roads_render.world_px(west, north, zoom, 256)
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    def px(points):
        return [(x - x0, y - y0) for x, y in (roads_render.world_px(p[0], p[1], zoom, 256) for p in points)]

    def lines(wkb):
        geometry = ogr.CreateGeometryFromWkb(bytes(wkb))
        if geometry.GetGeometryName() == "LINESTRING":
            yield geometry.GetPoints()
        else:
            for i in range(geometry.GetGeometryCount()):
                yield geometry.GetGeometryRef(i).GetPoints()

    for cls, rail_flags, wkb in sorted(segments, key=lambda s: rules.status(s[0], s[1])):
        colour = STATUS_COLOURS[rules.status(cls, rail_flags)]
        for points in lines(wkb):
            draw.line(px(points), fill=(*colour, 255), width=3)
    for (wkb,) in tunnels:
        for points in lines(wkb):
            draw.line(px(points), fill=(*TUNNEL, 255), width=3)
    base.alpha_composite(layer)
    return base


ROADS = "https://storage.googleapis.com/nature-watch-tiles/roads/2026-10/v1/roads.pmtiles"
ROAD_GREY = (200, 200, 200)


def colour_rail(red, top: bool):
    """RGBA from railways red (status × 16 + shade): colour by status, opacity rising with √(shade / steps)."""
    import numpy as np

    status, shade = red >> 4, red & 15
    rgba = np.zeros(red.shape + (4,), dtype=np.uint8)
    for value, colour in STATUS_COLOURS.items():
        if value:
            rgba[status == value, :3] = colour
    opacity = 0.2 + 0.75 * np.sqrt(shade / 8)
    rgba[..., 3] = np.where(status > 0, opacity * 255, 0).astype(np.uint8)
    return rgba


def overlay(path, zoom: int, bbox, top: bool, share_colour, level_colours, colour=None) -> Image.Image:
    """One archive at a zoom over bbox as RGBA, coloured by `colour`, or roads/render.py's colour_tile."""
    import numpy as np

    from transcode import decode_rgba

    roads_render.SHARE_COLOUR, roads_render.LEVEL_COLOURS = share_colour, level_colours
    west, south, east, north = bbox
    x0, y0 = roads_render.world_px(west, north, zoom, 512)
    x1, y1 = roads_render.world_px(east, south, zoom, 512)
    width, height = int(round(x1 - x0)), int(round(y1 - y0))
    out = np.zeros((height, width, 4), dtype=np.uint8)
    for (tx, ty), data in roads_render.archive_tiles(path, zoom, bbox).items():
        rgba = decode_rgba(data)
        red = np.where(rgba[..., 3] == 0, 0, rgba[..., 0]).astype(np.int32)
        coloured = (colour or roads_render.colour_tile)(red, top)
        ox, oy = int(round(tx * 512 - x0)), int(round(ty * 512 - y0))
        sx0, sy0, sx1, sy1 = max(0, -ox), max(0, -oy), min(512, width - ox), min(512, height - oy)
        if sx0 < sx1 and sy0 < sy1:
            out[oy + sy0 : oy + sy1, ox + sx0 : ox + sx1] = coloured[sy0:sy1, sx0:sx1]
    return Image.fromarray(out, "RGBA")


def sample(rail: str, zoom: int, bbox, top: bool, scale: int) -> Image.Image:
    roads = overlay(ROADS, zoom, bbox, top, ROAD_GREY, {v: ROAD_GREY for v in (1, 2, 3, 4)})
    railways = overlay(rail, zoom, bbox, top, None, None, colour_rail)
    base = roads_render.imagery(bbox, zoom + 1).resize(roads.size).convert("RGBA")
    base.alpha_composite(roads)
    base.alpha_composite(railways)
    if scale > 1:
        base = base.resize((base.width * scale, base.height * scale), Image.NEAREST)
    return base


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("name")
    c.add_argument("--bbox", type=float, nargs=4, required=True)
    c.add_argument("--zoom", type=int, default=14)
    c.add_argument("--out")
    t = sub.add_parser("sample")
    t.add_argument("name")
    t.add_argument("--rail", required=True, help="a local archive or an https URL")
    t.add_argument("--zoom", type=int, required=True)
    t.add_argument("--bbox", type=float, nargs=4)
    t.add_argument("--scale", type=int, default=1)
    args = p.parse_args()
    if args.cmd == "sample":
        import yaml

        bbox = args.bbox or {b["name"]: b for b in yaml.safe_load((HERE / "boxes.yaml").read_text())["boxes"]}[args.name]["bounds"]
        stem = Path(args.rail).stem
        stem = stem if args.name in stem else f"{stem}-{args.name}"
        out = DATA / "renders" / f"sample-{stem}-z{args.zoom}{'-' + '_'.join(f'{v:g}' for v in args.bbox) if args.bbox else ''}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        sample(args.rail, args.zoom, bbox, False, args.scale).convert("RGB").save(out)
        print(out)
    elif args.cmd == "check":
        out = Path(args.out) if args.out else DATA / "renders" / f"check-{args.name}-{'_'.join(f'{v:g}' for v in args.bbox)}-z{args.zoom}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        check(args.name, args.bbox, args.zoom).convert("RGB").save(out)
        print(out)


if __name__ == "__main__":
    main()
