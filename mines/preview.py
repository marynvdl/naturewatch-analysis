#!/usr/bin/env python3
"""Look at a Mines archive on a Mapbox map, in placeholder colours, with a year selector and each footprint's card.

  MAPBOX_ACCESS_TOKEN=... python mines/preview.py [--port 5173] [--remote] [--tiles data/mines/tiles]
  open http://localhost:5173/preview.html

Serves mines/preview.html and every *.pmtiles in --tiles with HTTP Range, on 127.0.0.1 only; the page lists them.
With --remote the page reads the published mines.pmtiles (the recipe's tiles.path) instead; open it on localhost, which
the tiles bucket allows by CORS. The map colours are chosen in the app, not here.
The token is read from the environment and handed to the page. It is not written anywhere.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tiles"))
sys.path.insert(0, str(HERE))

import cropland  # noqa: E402  tiles/cropland.py: serve_preview
import rules  # noqa: E402

RHINELAND = [6.0, 50.6, 7.0, 51.3]  # lignite pits and quarries, for the published archive


def config(tiles: Path, remote: str | None) -> dict:
    import yaml

    boxes = yaml.safe_load((HERE / "boxes.yaml").read_text())["boxes"]
    windows = {b["name"]: b["bounds"] for b in boxes if b["kind"] == "window"}
    windows["rhineland"] = RHINELAND
    archives = [remote] if remote else [f"/tiles/{p.name}" for p in sorted(tiles.glob("*.pmtiles"))]
    years = sorted({y for _, y in rules.PERIODS})
    layer = rules.TILES["layers"]["mines"]
    return {"token": os.environ.get("MAPBOX_ACCESS_TOKEN", ""), "archives": archives, "windows": windows,
            "years": years, "point_max_zoom": layer["point_max_zoom"], "card_min_zoom": layer["card_min_zoom"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=5173)  # the port the Mapbox token and the tiles bucket CORS allow
    parser.add_argument("--remote", action="store_true", help="read the published mines.pmtiles, not --tiles")
    parser.add_argument("--tiles", type=Path, default=HERE.parent / "data" / "mines" / "tiles")
    args = parser.parse_args()
    remote = rules.TILES["path"].replace("gs://", "https://storage.googleapis.com/") if args.remote else None
    if not os.environ.get("MAPBOX_ACCESS_TOKEN"):
        raise SystemExit("set MAPBOX_ACCESS_TOKEN (a public pk. token, such as the app's) and run again")
    cropland.serve_preview(HERE / "preview.html", args.tiles, lambda: config(args.tiles, remote), "MINES", args.port)


if __name__ == "__main__":
    main()
