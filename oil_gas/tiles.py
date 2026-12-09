#!/usr/bin/env python3
"""The Oil and gas tiles: one vector archive with three layers, from the window seed rows.

  python oil_gas/tiles.py permian      data/oil_gas/tiles/oil-gas-<name>.pmtiles, and a record of its sizes

Layers, each from its own Tippecanoe run, joined with tile-join:
  pipelines  the kept and proposed lines, `since`, `fuel`, `kind`, `source` and `proposed` at every zoom.
  sites      facilities, flares and GEM LNG units, `kind`, `since` and `proposed` at every zoom.
  wells      OGIM wells from WELL_MIN_ZOOM, `since` and `status` at every zoom, thinned where dense below the top zoom.
From CARD_MIN_ZOOM every feature also carries its card. A feature with no `since` is undated: shown in every year.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "roads"))
sys.path.insert(0, str(ROOT / "tiles"))
sys.path.append(str(HERE))

import pyramid  # noqa: E402  tiles/pyramid.py: read_archive
import rules  # noqa: E402  oil_gas/rules.py
import seed as roads_seed  # noqa: E402

DATA = ROOT / "data" / "oil_gas"
MIN_ZOOM = rules.TILES["min_zoom"]
MAX_ZOOM = rules.TILES["max_zoom"]
CARD_MIN_ZOOM = rules.TILES["card_min_zoom"]
SPEC = rules.TILES["layers"]
WELL_MIN_ZOOM = SPEC["wells"]["min_zoom"]
ATTRIBUTION = "; ".join(dict.fromkeys(
    s["attribution"] for s in (*rules.PIPES["sources"].values(), *rules.SITES["sources"].values())))
WHERE = {"pipelines": ("pipelines", "true"), "sites": ("sites", "kind <> 'well'"), "wells": ("sites", "kind = 'well'")}
# layer: (seed file, where, attributes at every zoom, card attributes)
LAYERS = {layer: (*WHERE[layer], tuple(SPEC[layer]["always"]), tuple(SPEC[layer]["card"])) for layer in WHERE}


def flags(layer: str) -> list[str]:
    spec = SPEC[layer]
    out = [f"--maximum-tile-bytes={spec['max_tile_bytes']}"]
    if "simplification" in spec:
        return [f"--simplification={spec['simplification']}", "--drop-smallest-as-needed", *out]
    return ["-r1", "--drop-densest-as-needed", *out]

def clean(props: dict) -> dict:
    return {k: v for k, v in props.items() if v is not None and v != ""}


def write_geojsons(con, layer: str, name: str, dest: Path) -> int:
    stem, where, always, card = LAYERS[layer]
    src = DATA / "features" / f"{stem}-{name}.parquet"
    cols = ", ".join(dict.fromkeys((*always, *card)))
    count = 0
    with dest.open("w") as handle:
        for row in con.execute(f"SELECT {cols}, ST_AsGeoJSON(geometry) FROM read_parquet('{src}') WHERE {where}").fetchall():
            values = dict(zip(dict.fromkeys((*always, *card)), row[:-1]))
            if "proposed" in values:
                values["proposed"] = 1 if values["proposed"] else None
            shape = json.loads(row[-1])
            base = clean({k: values[k] for k in always})
            low = SPEC[layer].get("min_zoom", MIN_ZOOM)
            handle.write(json.dumps({"type": "Feature", "properties": base, "geometry": shape,
                                     "tippecanoe": {"minzoom": low, "maxzoom": CARD_MIN_ZOOM - 1}}) + "\n")
            handle.write(json.dumps({"type": "Feature", "properties": clean(values), "geometry": shape,
                                     "tippecanoe": {"minzoom": CARD_MIN_ZOOM, "maxzoom": MAX_ZOOM}}) + "\n")
            count += 1
    return count


def build(name: str) -> dict:
    started = time.perf_counter()
    con = roads_seed.connect()
    work = DATA / "work"
    work.mkdir(parents=True, exist_ok=True)
    parts, written = [], {}
    for layer in LAYERS:
        source = work / f"{layer}-{name}.geojsons"
        written[layer] = write_geojsons(con, layer, name, source)
        part = work / f"{layer}-{name}.pmtiles"
        subprocess.run(["tippecanoe", "-o", str(part), "--force", "-l", layer, "-Z", str(MIN_ZOOM), "-z", str(MAX_ZOOM),
                        *flags(layer), "-P", "--quiet", str(source)], check=True)
        parts.append(part)
    dest = DATA / "tiles" / f"oil-gas-{name}.pmtiles"
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["tile-join", "-o", str(dest), "--force", "-n", "oil-gas", "-N",
                    f"{rules.PIPES['title']}; {rules.SITES['title']}", "-A", ATTRIBUTION, "--no-tile-size-limit",
                    "--quiet", *map(str, parts)], check=True)
    by_zoom: dict[int, dict] = {}
    for (z, _x, _y), data in pyramid.read_archive(dest):
        stat = by_zoom.setdefault(z, {"tiles": 0, "bytes": 0, "largest": 0})
        stat["tiles"] += 1
        stat["bytes"] += len(data)
        stat["largest"] = max(stat["largest"], len(data))
    record = {"archive": dest.name, "features_written": written, "bytes": dest.stat().st_size,
              "zooms": {str(z): by_zoom[z] for z in sorted(by_zoom)},
              "wall_seconds": round(time.perf_counter() - started, 1),
              "peak_memory_bytes": roads_seed.peak_memory_bytes()}
    (DATA / "tiles" / f"oil-gas-{name}.json").write_text(json.dumps(record, indent=1))
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name")
    args = parser.parse_args()
    print(json.dumps(build(args.name), indent=1))


if __name__ == "__main__":
    main()
