#!/usr/bin/env python3
"""The Oil and gas tiles: one vector archive with three layers, from seed rows.

  python oil_gas/tiles.py permian      data/oil_gas/tiles/oil-gas-<name>.pmtiles, and a record of its sizes

A window reads its task 01 features; the Batch tiles job (oil_gas/batch.py submit tiles) reads the seed blocks. Both
run build_archive, so a window and the world are tiled by the same code.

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
# layer: (input, where, attributes at every zoom, card attributes). The inputs are "pipelines" and "sites".
LAYERS = {layer: (*WHERE[layer], tuple(SPEC[layer]["always"]), tuple(SPEC[layer]["card"])) for layer in WHERE}


def flags(layer: str) -> list[str]:
    spec = SPEC[layer]
    out = [f"--maximum-tile-bytes={spec['max_tile_bytes']}"]
    if "simplification" in spec:
        return [f"--simplification={spec['simplification']}", "--drop-smallest-as-needed", *out]
    return ["-r1", "--drop-densest-as-needed", *out]

def clean(props: dict) -> dict:
    return {k: v for k, v in props.items() if v is not None and v != ""}


def layer_features(layer: str, values: dict, shape: dict) -> list[dict]:
    """A row's two features: its `always` attributes below CARD_MIN_ZOOM, and with its card from there."""
    _stem, _where, always, _card = LAYERS[layer]
    values = dict(values)
    if "proposed" in values:
        values["proposed"] = 1 if values["proposed"] else None
    low = SPEC[layer].get("min_zoom", MIN_ZOOM)
    return [
        {"type": "Feature", "properties": clean({k: values[k] for k in always}), "geometry": shape,
         "tippecanoe": {"minzoom": low, "maxzoom": CARD_MIN_ZOOM - 1}},
        {"type": "Feature", "properties": clean(values), "geometry": shape,
         "tippecanoe": {"minzoom": CARD_MIN_ZOOM, "maxzoom": MAX_ZOOM}},
    ]


def write_layer(con, layer: str, paths: list[str], handle, batch_rows: int = 50_000) -> int:
    """Write a layer's features from each GeoParquet file in turn (a window, or one seed block at a time). Returns
    the rows written."""
    _stem, where, always, card = LAYERS[layer]
    columns = tuple(dict.fromkeys((*always, *card)))
    count = 0
    for path in paths:
        result = con.execute(f"SELECT {', '.join(columns)}, ST_AsGeoJSON(geometry) FROM read_parquet('{path}') "
                             f"WHERE {where}")
        while rows := result.fetchmany(batch_rows):
            for row in rows:
                for feature in layer_features(layer, dict(zip(columns, row[:-1])), json.loads(row[-1])):
                    handle.write(json.dumps(feature) + "\n")
                count += 1
    return count


def tippecanoe_args(layer: str, source: Path, dest: Path, temp: Path | None = None) -> list[str]:
    extra = ["-t", str(temp)] if temp else []
    return ["tippecanoe", "-o", str(dest), "--force", "-l", layer, "-Z", str(MIN_ZOOM), "-z", str(MAX_ZOOM),
            *flags(layer), "-P", "--quiet", *extra, str(source)]


def tile_join_args(parts: list[Path], dest: Path) -> list[str]:
    return ["tile-join", "-o", str(dest), "--force", "-n", "oil-gas", "-N",
            f"{rules.PIPES['title']}; {rules.SITES['title']}", "-A", ATTRIBUTION, "--no-tile-size-limit",
            "--quiet", *map(str, parts)]


def zoom_stats(archive: Path) -> dict[str, dict]:
    by_zoom: dict[int, dict] = {}
    for (z, _x, _y), data in pyramid.read_archive(archive):
        stat = by_zoom.setdefault(z, {"tiles": 0, "bytes": 0, "largest": 0})
        stat["tiles"] += 1
        stat["bytes"] += len(data)
        stat["largest"] = max(stat["largest"], len(data))
    return {str(z): by_zoom[z] for z in sorted(by_zoom)}


def metadata(archive: Path) -> dict:
    from pmtiles.reader import MmapSource, Reader

    with open(archive, "rb") as handle:
        return Reader(MmapSource(handle)).metadata()


def build_archive(con, inputs: dict[str, list[str]], work: Path, dest: Path) -> dict:
    """Each layer's features from the "pipelines" and "sites" GeoParquet files, its own Tippecanoe run, then tile-join
    into dest. Returns per layer the rows written, seconds, bytes and largest tile per zoom, and Tippecanoe's
    `strategies` (what it dropped or gathered, absent when nothing was)."""
    work.mkdir(parents=True, exist_ok=True)
    temp = work / "tippecanoe-tmp"
    temp.mkdir(exist_ok=True)
    parts, layers = [], {}
    for layer, (stem, *_rest) in LAYERS.items():
        started = time.perf_counter()
        source = work / f"{layer}.geojsons"
        with source.open("w") as handle:
            rows = write_layer(con, layer, inputs.get(stem, []), handle)
        written = time.perf_counter()
        part = work / f"{layer}.pmtiles"
        subprocess.run(tippecanoe_args(layer, source, part, temp), check=True)
        source.unlink()
        layers[layer] = {"rows": rows, "geojson_seconds": round(written - started, 1),
                         "tippecanoe_seconds": round(time.perf_counter() - written, 1),
                         "bytes": part.stat().st_size, "zooms": zoom_stats(part),
                         "strategies": metadata(part).get("strategies")}
        parts.append(part)
    started = time.perf_counter()
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(tile_join_args(parts, dest), check=True)
    for part in parts:
        part.unlink()
    return {"layers": layers, "join_seconds": round(time.perf_counter() - started, 1)}


def build(name: str) -> dict:
    """A window archive from the task 01 window features."""
    started = time.perf_counter()
    con = roads_seed.connect()
    inputs = {stem: [str(DATA / "features" / f"{stem}-{name}.parquet")] for stem in ("pipelines", "sites")}
    dest = DATA / "tiles" / f"oil-gas-{name}.pmtiles"
    built = build_archive(con, inputs, DATA / "work" / name, dest)
    record = {"archive": dest.name, "features_written": {k: v["rows"] for k, v in built["layers"].items()},
              "bytes": dest.stat().st_size, "zooms": zoom_stats(dest), **built,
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
