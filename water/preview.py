#!/usr/bin/env python3
"""Look at a Water archive on a Mapbox map, in placeholder blues, with each feature's card on click.

  MAPBOX_ACCESS_TOKEN=... python water/preview.py [--port 5173] [--remote]
  open http://localhost:5173/preview.html

Serves water/preview.html and every data/water/tiles/*.pmtiles with HTTP Range, on 127.0.0.1 only; the page lists them.
With --remote the page reads the published water.pmtiles (the recipe's tiles.path) instead; open it on localhost, which
the tiles bucket allows by CORS. The map colours are chosen in the app, not here.
The token is read from the environment and handed to the page. It is not written anywhere.
"""
from __future__ import annotations

import argparse
import http.server
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tiles"))
sys.path.insert(0, str(HERE))

import cropland  # noqa: E402  tiles/cropland.py: the Range handler
import rules  # noqa: E402

TILES = HERE.parent / "data" / "water" / "tiles"
REMOTE: str | None = None
KRUGER = [30.85, -25.55, 32.05, -22.3]  # Kruger National Park, which the user asked to see


def config() -> dict:
    import yaml

    boxes = yaml.safe_load((HERE / "boxes.yaml").read_text())["boxes"]
    windows = {b["name"]: b["bounds"] for b in boxes if b["kind"] == "window"}
    windows["kruger"] = KRUGER
    archives = [REMOTE] if REMOTE else [f"/tiles/{p.name}" for p in sorted(TILES.glob("*.pmtiles"))]
    return {"token": os.environ.get("MAPBOX_ACCESS_TOKEN", ""), "archives": archives, "windows": windows,
            "point_max_zoom": rules.DAMS["tiles"]["layers"]["dams"]["point_max_zoom"]}


class Handler(cropland.ByteRangeHandler):
    def translate_path(self, path: str) -> str:
        path = path.split("?", 1)[0]
        if path in ("/", "/preview.html"):
            return str(HERE / "preview.html")
        if path.startswith("/tiles/"):
            return str(TILES / Path(path).name)
        return str(HERE / "missing")

    def do_GET(self):
        if self.path.split("?", 1)[0] == "/config.js":
            body = ("window.WATER = " + json.dumps(config()) + ";").encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def log_message(self, *args) -> None:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=5173)  # the port the Mapbox token and the tiles bucket CORS allow
    parser.add_argument("--remote", action="store_true", help="read the published water.pmtiles, not data/water/tiles")
    args = parser.parse_args()
    if args.remote:
        global REMOTE
        REMOTE = rules.DAMS["tiles"]["path"].replace("gs://", "https://storage.googleapis.com/")
    if not os.environ.get("MAPBOX_ACCESS_TOKEN"):
        raise SystemExit("set MAPBOX_ACCESS_TOKEN (a public pk. token, such as the app's) and run again")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"preview http://localhost:{args.port}/preview.html", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
