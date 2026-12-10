#!/usr/bin/env python3
"""Look at an Oil and gas archive on a Mapbox map, with a year selector and each feature's card.

  MAPBOX_ACCESS_TOKEN=... python oil_gas/preview.py [--port 5173] [--remote] [--tiles data/oil_gas/tiles]
  open http://localhost:5173/preview.html

Serves oil_gas/preview.html and every *.pmtiles in --tiles with HTTP Range, on 127.0.0.1 only; the page lists them.
With --remote the page reads the published oil-gas.pmtiles (the recipe's tiles.path) instead; open it on localhost,
which the tiles bucket's CORS allows.
Every feature is drawn in one placeholder colour. The map colours are chosen in the app, not here.
The token is read from the environment and handed to the page. It is not written anywhere.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tiles"))

import cropland  # noqa: E402  tiles/cropland.py: serve_preview


def _tiles_module():
    """oil_gas/tiles.py, loaded under its own name, for its zooms."""
    spec = importlib.util.spec_from_file_location("oil_gas_tiles", HERE / "tiles.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def config(tiles: Path, remote: str | None = None) -> dict:
    t = _tiles_module()
    boxes = yaml.safe_load((HERE / "boxes.yaml").read_text())["boxes"]
    return {"token": os.environ.get("MAPBOX_ACCESS_TOKEN", ""),
            "archives": [remote] if remote else [f"/tiles/{p.name}" for p in sorted(tiles.glob("*.pmtiles"))],
            "windows": {b["name"]: b["bounds"] for b in boxes if b["kind"] in ("window", "view")},
            "checks": {b["name"]: b["bounds"] for b in boxes if b["kind"] == "check"},
            "years": [*range(1920, 2000, 10), *range(2000, 2027)],
            "well_min_zoom": t.WELL_MIN_ZOOM, "card_min_zoom": t.CARD_MIN_ZOOM}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=5173)  # the port the Mapbox token and the tiles bucket CORS allow
    parser.add_argument("--tiles", type=Path, default=HERE.parent / "data" / "oil_gas" / "tiles")
    parser.add_argument("--remote", action="store_true", help="read the published oil-gas.pmtiles, not --tiles")
    args = parser.parse_args()
    if not os.environ.get("MAPBOX_ACCESS_TOKEN"):
        raise SystemExit("set MAPBOX_ACCESS_TOKEN (a public pk. token, such as the app's) and run again")
    remote = (_tiles_module().rules.TILES["path"].replace("gs://", "https://storage.googleapis.com/")
              if args.remote else None)
    cropland.serve_preview(HERE / "preview.html", args.tiles, lambda: config(args.tiles, remote), "OILGAS", args.port)


if __name__ == "__main__":
    main()
