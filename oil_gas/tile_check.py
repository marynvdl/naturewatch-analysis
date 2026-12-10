#!/usr/bin/env python3
"""Check an Oil and gas archive against the sprouts in a window.

  python oil_gas/tile_check.py data/oil_gas/tiles-pilot/oil-gas-<blocks>.pmtiles permian
      data/oil_gas/check/<archive>-<window>.json
  python oil_gas/tile_check.py https://storage.googleapis.com/nature-watch-tiles/oil-gas/2026-10/v1/oil-gas.pmtiles permian
      the published archive, read over HTTP with Range requests

The archive's zoom 13 features in the window are burned with the sprout's own rules (oil_gas/sprout.py burn_pipelines
and burn_sites) on the sprout grid, and compared cell by cell with a cut of the sprout VRTs: marked cells, `sources`
or `kind`, and `since`. A cell marked in only one of them is counted as "near" when the other marks a cell next to it:
the tiles are simplified and quantised, and a point on a cell edge may land in either cell. The sites and wells are
also counted by kind against the seed rows in the window.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from osgeo import gdal
from scipy import ndimage

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "roads"))
sys.path.append(str(HERE))

import rules  # noqa: E402  oil_gas/rules.py
import seed as roads_seed  # noqa: E402

gdal.UseExceptions()
DATA = ROOT / "data" / "oil_gas"


def _load(name: str):
    import importlib.util

    spec = importlib.util.spec_from_file_location(f"oil_gas_{name}", HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"oil_gas_{name}"] = module
    spec.loader.exec_module(module)
    return module


sprout = _load("sprout")
batch = _load("batch")
tiles = batch.tiles_module()


def window_bounds(name: str) -> tuple[float, float, float, float]:
    return tuple(sprout.load_box(name)["bounds"])


def top_zoom_features(archive: str, bounds, work: Path) -> dict[str, Path]:
    found = {}
    for layer in tiles.LAYERS:
        dest = work / f"{layer}.fgb"
        dest.unlink(missing_ok=True)
        src = gdal.OpenEx(archive, gdal.OF_VECTOR, open_options=[f"ZOOM_LEVEL={tiles.MAX_ZOOM}"])
        gdal.VectorTranslate(str(dest), src, options=gdal.VectorTranslateOptions(
            format="FlatGeobuf", layers=[layer], spatFilter=list(bounds), spatSRS="EPSG:4326",
            dstSRS="EPSG:4326", layerName=layer, geometryType="GEOMETRY"))
        found[layer] = dest
    return found


def views(con, found: dict[str, Path]) -> None:
    """`pipes` and `sites` as the sprout burns read them. A tile's `proposed` is 1 or absent, and a layer with no
    dated or proposed feature in the window has no such column."""
    def read(layer: str, kind: str) -> str:
        src = f"ST_Read('{found[layer]}')"
        names = {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {src}").fetchall()}
        proposed = "coalesce(proposed, 0) = 1" if "proposed" in names else "false"
        since = "since::INTEGER" if "since" in names else "NULL::INTEGER"
        geometry = "geom" if layer == "pipelines" else "unnest(ST_Dump(geom)).geom"  # a tile may hold MultiPoints
        return f"SELECT {kind} AS {'source' if layer == 'pipelines' else 'kind'}, {proposed} AS proposed, " \
               f"{since} AS since, {geometry} AS geometry FROM {src}"

    con.execute(f"CREATE OR REPLACE TABLE pipes AS {read('pipelines', 'source')}")
    con.execute(f"CREATE OR REPLACE TABLE sites AS {read('sites', 'kind')} UNION ALL {read('wells', chr(39) + 'well' + chr(39))}")


def window_blocks(bounds) -> list[str]:
    west, south, east, north = bounds
    out = []
    for block in batch.blocks.all_blocks():
        bw, bs, be, bn = batch.blocks.bounds(block)
        if bw < east and be > west and bs < north and bn > south:
            out.append(block)
    return out


def fetch(gs_path: str, local: Path) -> Path | None:
    """A bucket object, copied once with gcloud (GDAL has no credentials on this computer). None when absent."""
    import subprocess

    if not local.exists():
        local.parent.mkdir(parents=True, exist_ok=True)
        done = subprocess.run(["gcloud", "storage", "cp", gs_path, str(local)], capture_output=True, text=True)
        if done.returncode:
            return None
    return local


def sprout_cut(layer: str, bounds) -> tuple[np.ndarray, np.ndarray]:
    """The window of a sprout's block COGs, on the same snapped grid as the burns."""
    west, north, cols, rows = sprout.roads_sprout.snapped(bounds, sprout.PIXEL, sprout.ORIGIN)
    cogs = [str(p) for b in window_blocks(bounds)
            if (p := fetch(batch.sprout_object(layer, b, "tif"), DATA / "check" / "sprout" / layer / f"{b}.tif"))]
    if not cogs:
        return np.zeros((rows, cols), np.uint8), np.zeros((rows, cols), np.uint8)
    vrt = gdal.BuildVRT("", cogs)
    gt = vrt.GetGeoTransform()
    xoff, yoff = round((west - gt[0]) / gt[1]), round((north - gt[3]) / gt[5])
    return tuple(vrt.GetRasterBand(i).ReadAsArray(xoff, yoff, cols, rows) for i in (1, 2))


def compare(sprout_value: np.ndarray, sprout_since: np.ndarray, tile_value: np.ndarray, tile_since: np.ndarray) -> dict:
    s, t = sprout_value > 0, tile_value > 0
    both = s & t
    only_s, only_t = s & ~t, t & ~s
    ring = np.ones((3, 3), dtype=bool)
    near_s = only_s & ndimage.binary_dilation(t, ring)
    near_t = only_t & ndimage.binary_dilation(s, ring)
    value_differs = both & (sprout_value != tile_value)
    since_differs = both & (sprout_since != tile_since)
    return {"sprout_cells": int(s.sum()), "tile_cells": int(t.sum()), "in_both": int(both.sum()),
            "only_sprout": int(only_s.sum()), "only_sprout_near": int(near_s.sum()),
            "only_tiles": int(only_t.sum()), "only_tiles_near": int(near_t.sum()),
            "value_differs": int(value_differs.sum()), "since_differs": int(since_differs.sum()),
            "sprout_dated": int((sprout_since > 0).sum()), "tile_dated": int((tile_since > 0).sum())}


def seed_kinds(con, bounds) -> dict[str, int]:
    """The seed's sites in the window by kind, from the seed blocks the window touches."""
    west, south, east, north = bounds
    paths = [str(p) for b in window_blocks(bounds)
             if (p := fetch(batch.seed_object("oil-gas-sites", b, "parquet"), DATA / "check" / "seed" / f"{b}.parquet"))]
    if not paths:
        return {}
    rows = con.execute(f"SELECT kind, count(*) FROM read_parquet({paths}) WHERE ST_X(geometry) BETWEEN {west} AND {east} "
                       f"AND ST_Y(geometry) BETWEEN {south} AND {north} GROUP BY 1 ORDER BY 1").fetchall()
    return {k: int(n) for k, n in rows}


def tile_kinds(con, found: dict[str, Path], bounds) -> dict[str, int]:
    """The archive's sites and wells in the window by kind. A point near a tile edge is in both tiles, so a point is
    counted once for each distinct set of attributes, its card included, at a place rounded to about 1 m: the
    copies in two tiles differ by float noise."""
    west, south, east, north = bounds
    counts: dict[str, int] = {}
    for layer, kind in (("sites", "kind"), ("wells", "'well'")):
        src = f"ST_Read('{found[layer]}')"
        names = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {src}").fetchall()
                 if r[0] not in ("geom", "OGC_FID", "mvt_id")]  # GDAL numbers each tile's copy
        rows = con.execute(
            f"SELECT {kind}, count(*) FROM (SELECT DISTINCT {', '.join(names)}, round(ST_X(g.geom), 5) AS x, round(ST_Y(g.geom), 5) AS y "
            f"FROM (SELECT *, unnest(ST_Dump(geom)) AS g FROM {src}) "
            f"WHERE ST_X(g.geom) BETWEEN {west} AND {east} AND ST_Y(g.geom) BETWEEN {south} AND {north}) GROUP BY 1"
        ).fetchall()
        counts.update({k: int(n) for k, n in rows})
    return dict(sorted(counts.items()))


def check(archive: str, window: str) -> dict:
    started = time.perf_counter()
    bounds = window_bounds(window)
    work = DATA / "check" / "work"
    work.mkdir(parents=True, exist_ok=True)
    con = roads_seed.connect()
    found = top_zoom_features(archive, bounds, work)
    views(con, found)
    sources, since = sprout.burn_pipelines(con, "pipes", bounds, work)
    pipes = compare(*sprout_cut("pipelines", bounds), sources, since)
    kind, k_since = sprout.burn_sites(con, "sites", bounds, work)
    sites = compare(*sprout_cut("oil-gas-sites", bounds), kind, k_since)
    name = Path(archive.split("/")[-1]).stem
    record = {"archive": archive, "window": window, "bounds": bounds, "pipelines": pipes, "sites": sites,
              "kinds": {"seed": seed_kinds(con, bounds), "tiles": tile_kinds(con, found, bounds)},
              "wall_seconds": round(time.perf_counter() - started, 1)}
    out = DATA / "check" / f"{name}-{window}.json"
    out.write_text(json.dumps(record, indent=1))
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("archive", help="a local path, or an https URL")
    parser.add_argument("window")
    args = parser.parse_args()
    archive = args.archive
    if archive.startswith("https://"):
        archive = "/vsicurl/" + archive
    print(json.dumps(check(archive, args.window), indent=1))


if __name__ == "__main__":
    main()
