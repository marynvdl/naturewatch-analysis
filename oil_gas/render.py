#!/usr/bin/env python3
"""Draw the oil and gas sources over imagery, for the comparison in oil_gas/README.md.

  python oil_gas/render.py check niger_delta --zoom 9                  the whole window
  python oil_gas/render.py check niger_delta --bbox W S E N --zoom 14  one check box (or --box <name> from boxes.yaml)
  python oil_gas/render.py merged permian --box pm_malaga --zoom 15    the seed rows after the merge
  python oil_gas/render.py sample permian --zoom 8 [--year 2000]         the tile sample, as the map draws it
  python oil_gas/render.py sample permian --zoom 13 --box pm_malaga --archive data/oil_gas/tiles-pilot/<file>.pmtiles

Writes data/oil_gas/renders/check-<name>-z<zoom>.png. Pipelines are coloured by source: Global Energy Monitor oil red and
gas orange, OGIM blue, OpenStreetMap tagged for oil or gas green and untagged pale green. OGIM wells are white dots,
facilities magenta, flaring detections yellow. Imagery tiles are cached in data/oil_gas/imagery/.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "roads"))

import render as roads_render  # noqa: E402
import seed as roads_seed  # noqa: E402

DATA = ROOT / "data" / "oil_gas"
roads_seed.DATA = DATA  # the imagery cache sits under data/oil_gas/
WINDOWS = DATA / "windows"

LINES = [  # (window file stem, colour, width, where)
    ("osm", (170, 230, 150), 2, "class = 'pipeline' AND source_tags['substance'] IS NULL"),
    ("osm", (40, 170, 60), 3, "class = 'pipeline' AND source_tags['substance'] IS NOT NULL"),
    ("Oil_and_Natural_Gas_Pipelines", (40, 110, 230), 3, "true"),
    ("gem_gas", (245, 150, 30), 3, "true"),
    ("gem_oil", (220, 30, 30), 3, "true"),
]
POINTS = [  # (window file stem, colour, radius)
    ("Natural_Gas_Flaring_Detections", (250, 230, 40), 4),
    ("Oil_and_Natural_Gas_Wells", (255, 255, 255), 2),
    *[(layer, (230, 40, 200), 4) for layer in (
        "Natural_Gas_Compressor_Stations", "Gathering_and_Processing", "Crude_Oil_Refineries", "LNG_Facilities",
        "Petroleum_Terminals", "Stations_Other", "Tank_Battery", "Injection_and_Disposal", "Offshore_Platforms")],
]


def has_rows(con, path: Path) -> bool:
    """An empty window file has no GeoParquet metadata, so its geometry reads as a blob: skip it."""
    return path.exists() and con.execute(f"SELECT count(*) FROM read_parquet('{path}')").fetchone()[0] > 0


def features(name: str, bbox):
    con = roads_seed.connect()
    env = "ST_MakeEnvelope({}, {}, {}, {})".format(*bbox)
    lines, points = [], []
    for stem, colour, width, where in LINES:
        path = WINDOWS / f"{stem}-{name}.parquet"
        if has_rows(con, path):
            lines += [(colour, width, wkb) for (wkb,) in con.execute(
                f"SELECT ST_AsWKB(geometry) FROM read_parquet('{path}') "
                f"WHERE geometry IS NOT NULL AND {where} AND ST_Intersects(geometry, {env})").fetchall()]
    for stem, colour, radius in POINTS:
        path = WINDOWS / f"{stem}-{name}.parquet"
        if has_rows(con, path):
            points += [(colour, radius, x, y) for x, y in con.execute(
                f"SELECT ST_X(c), ST_Y(c) FROM (SELECT ST_Centroid(geometry) c FROM read_parquet('{path}') "
                f"WHERE geometry IS NOT NULL AND ST_Intersects(geometry, {env}))").fetchall()]
    return lines, points


MERGED = {"osm": (60, 200, 80), "gem": (230, 40, 40), "ogim": (50, 120, 235)}
SITE_COLOURS = {"well": (255, 255, 255), "flare": (250, 230, 40)}  # every other kind magenta


def merged_features(name: str, bbox):
    """The seed rows of a window: kept pipelines by source (proposed ones thin), and sites."""
    con = roads_seed.connect()
    env = "ST_MakeEnvelope({}, {}, {}, {})".format(*bbox)
    feats = DATA / "features"
    lines = [(MERGED[s], 1 if proposed else 3, wkb) for s, proposed, wkb in con.execute(
        f"SELECT source, proposed, ST_AsWKB(geometry) FROM read_parquet('{feats / f'pipelines-{name}.parquet'}') "
        f"WHERE ST_Intersects(geometry, {env}) ORDER BY source = 'gem'").fetchall()]
    points = [(SITE_COLOURS.get(k, (230, 40, 200)), 2 if k == "well" else 4, x, y) for k, x, y in con.execute(
        f"SELECT kind, ST_X(geometry), ST_Y(geometry) FROM read_parquet('{feats / f'sites-{name}.parquet'}') "
        f"WHERE ST_Intersects(geometry, {env})").fetchall()]
    return lines, points


def check(name: str, bbox, zoom: int, merged: bool = False) -> Image.Image:
    from osgeo import ogr

    west, south, east, north = bbox
    base = roads_render.imagery(bbox, zoom).convert("RGBA")
    x0, y0 = roads_render.world_px(west, north, zoom, 256)
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    def px(x, y):
        wx, wy = roads_render.world_px(x, y, zoom, 256)
        return wx - x0, wy - y0

    def parts(geometry):
        if geometry.GetGeometryCount():
            for i in range(geometry.GetGeometryCount()):
                yield from parts(geometry.GetGeometryRef(i))
        else:
            yield geometry.GetPoints() or []

    lines, points = (merged_features if merged else features)(name, bbox)
    for colour, width, wkb in lines:
        for pts in parts(ogr.CreateGeometryFromWkb(bytes(wkb))):
            if len(pts) > 1:
                draw.line([px(p[0], p[1]) for p in pts], fill=(*colour, 255), width=width)
    for colour, r, x, y in points:
        cx, cy = px(x, y)
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(*colour, 255), outline=(0, 0, 0, 255))
    base.alpha_composite(layer)
    return base


# Placeholder colours, one brown hue by shade: built pipelines darkest, facilities, flares, wells lightest. Proposed
# lines are drawn thin. Task 04 in naturewatch-app chooses the map colours.
SAMPLE = {"pipeline": (70, 40, 15), "proposed": (150, 110, 70), "site": (170, 95, 25), "flare": (230, 160, 40),
          "well": (245, 215, 165)}


def sample(name: str, bbox, zoom: int, year: int | None, archive: Path | None = None) -> Image.Image:
    """An archive at one zoom over imagery, as the map would draw it in `year` (every feature when None). The window's
    own archive unless another is given, such as the Batch pilot's."""
    import json
    import subprocess

    archive = archive or DATA / "tiles" / f"oil-gas-{name}.pmtiles"
    west, south, east, north = bbox
    base = roads_render.imagery(bbox, zoom).convert("RGBA")
    x0, y0 = roads_render.world_px(west, north, zoom, 256)
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    def px(points):
        return [(x - x0, y - y0) for x, y in (roads_render.world_px(p[0], p[1], zoom, 256) for p in points)]

    for name_layer in ("pipelines", "sites", "wells"):
        out = subprocess.run(
            ["ogr2ogr", "-f", "GeoJSONSeq", "/vsistdout/", str(archive), "-oo", f"ZOOM_LEVEL={zoom}",
             "-t_srs", "EPSG:4326", "-spat_srs", "EPSG:4326", "-spat", *map(str, bbox), name_layer],
            check=True, capture_output=True, text=True).stdout
        for line in out.splitlines():
            feature = json.loads(line)
            props, geometry = feature["properties"], feature["geometry"]
            if year is not None and props.get("since") and props["since"] > year:
                continue
            if name_layer == "pipelines":
                colour, width = (SAMPLE["proposed"], 1) if props.get("proposed") else (SAMPLE["pipeline"], 2)
                parts = geometry["coordinates"] if geometry["type"].startswith("Multi") else [geometry["coordinates"]]
                for part in parts:
                    draw.line(px(part), fill=(*colour, 255), width=width)
                continue
            colour = SAMPLE["well"] if name_layer == "wells" else SAMPLE["flare" if props.get("kind") == "flare" else "site"]
            r = 1.5 if name_layer == "wells" else 3
            for x, y in px([geometry["coordinates"]] if geometry["type"] == "Point" else geometry["coordinates"]):
                draw.ellipse((x - r, y - r, x + r, y + r), fill=(*colour, 255))
    base.alpha_composite(layer)
    return base


def main() -> None:
    import yaml

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=["check", "merged", "sample"])
    parser.add_argument("--year", type=int)
    parser.add_argument("window")
    parser.add_argument("--zoom", type=int, default=9)
    parser.add_argument("--bbox", type=float, nargs=4)
    parser.add_argument("--box", help="a check box in boxes.yaml")
    parser.add_argument("--archive", type=Path, help="with sample: the archive to draw, instead of the window's")
    args = parser.parse_args()
    boxes = {b["name"]: b for b in yaml.safe_load((HERE / "boxes.yaml").read_text())["boxes"]}
    bbox = args.bbox or boxes[args.box or args.window]["bounds"]
    label = args.box or ("window" if not args.bbox else "_".join(f"{v:g}" for v in args.bbox))
    out = DATA / "renders" / f"{args.mode}-{args.window}-{label}-z{args.zoom}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    if args.mode == "sample":
        tag = f"-{args.archive.stem}" if args.archive else ""
        out = out.with_name(out.stem + tag + (f"-{args.year}" if args.year else "") + ".png")
        sample(args.window, bbox, args.zoom, args.year, args.archive).convert("RGB").save(out)
    else:
        check(args.window, bbox, args.zoom, args.mode == "merged").convert("RGB").save(out)
    print(out)


if __name__ == "__main__":
    main()
