#!/usr/bin/env python3
"""Compare the pipeline sources in each window on the sprout grid, and count the wells and facilities.

  python oil_gas/compare.py window niger_delta    data/oil_gas/compare/<name>.json and <name>-layers.tif

Each source is burnt onto the grid, EPSG:4326 at 0.00025°, as the sprout will: a line marks every cell it touches. The
agreement of source A with source B is the share of A's cells within 100 m and within 500 m of a B cell, measured with
a distance transform in metres at the window's middle latitude. Lengths are the vector lengths clipped to the window,
on the spheroid; the km "near" another source is that length times the share.

OpenStreetMap pipelines are split into those tagged for oil or gas, those tagged for something else, and untagged ones.
Untagged lines are also measured against every oil and gas feature (GEM and OGIM pipelines, OSM oil and gas lines,
wells, facilities and flares), to see how many are likely oil or gas.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import yaml
from osgeo import gdal
from scipy import ndimage

HERE = Path(__file__).parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "roads"))

import seed as roads_seed  # noqa: E402  roads/seed.py: connect
import sprout as roads_sprout  # noqa: E402  roads/sprout.py: grid snapping

gdal.UseExceptions()

DATA = ROOT / "data" / "oil_gas"
WINDOWS = DATA / "windows"
PIXEL = 0.00025
ORIGIN = (-180.0, 90.0)
METRES_PER_DEGREE = 111_320.0
DISTANCES_M = (100, 500)
OIL_GAS_SUBSTANCES = ("gas", "oil", "ngl", "lpg", "hydrocarbons", "petroleum", "fuel", "natural_gas", "crude_oil",
                      "condensate", "lng", "cng", "diesel", "gasoline", "kerosene", "naphtha")
FACILITY_LAYERS = ("Natural_Gas_Compressor_Stations", "Gathering_and_Processing", "Crude_Oil_Refineries",
                   "LNG_Facilities", "Petroleum_Terminals", "Stations_Other", "Tank_Battery", "Injection_and_Disposal",
                   "Offshore_Platforms")
COUNTED = ("Oil_and_Natural_Gas_Wells", "Natural_Gas_Flaring_Detections", "ML_Oil_and_Natural_Gas_Well_Pads",
           "Oil_and_Natural_Gas_Fields", "Oil_and_Natural_Gas_License_Blocks", "Equipment_and_Components",
           *FACILITY_LAYERS, "gem_lng")


def load_box(name: str) -> dict:
    return {b["name"]: b for b in yaml.safe_load((HERE / "boxes.yaml").read_text())["boxes"]}[name]


def path(stem: str, name: str) -> Path:
    return WINDOWS / f"{stem}-{name}.parquet"


def has_rows(con, stem: str, name: str) -> bool:
    """An empty window file has no GeoParquet metadata, so its geometry reads as a blob: treat it as absent."""
    p = path(stem, name)
    return p.exists() and con.execute(f"SELECT count(*) FROM read_parquet('{p}')").fetchone()[0] > 0


def queries(con, name: str) -> dict[str, str]:
    oil_gas = ", ".join(f"'{s}'" for s in OIL_GAS_SUBSTANCES)
    substance = "lower(coalesce(source_tags['substance'], ''))"
    osm = f"read_parquet('{path('osm', name)}')"

    def gem(where: str = "true") -> str:
        return " UNION ALL ".join(f"SELECT geometry FROM read_parquet('{path(s, name)}') WHERE geometry IS NOT NULL "
                                  f"AND {where}" for s in ("gem_oil", "gem_gas") if has_rows(con, s, name))

    out = {
        "gem": gem(),
        "gem_operating": gem("Status = 'operating'"),
        "ogim": f"SELECT geometry FROM read_parquet('{path('Oil_and_Natural_Gas_Pipelines', name)}')",
        "osm_oil_gas": f"SELECT geometry FROM {osm} WHERE class = 'pipeline' AND {substance} IN ({oil_gas})",
        "osm_other": f"SELECT geometry FROM {osm} WHERE class = 'pipeline' AND {substance} NOT IN ({oil_gas}, '')",
        "osm_untagged": f"SELECT geometry FROM {osm} WHERE class = 'pipeline' AND {substance} = ''",
    }
    sites = [f"SELECT geometry FROM read_parquet('{path(s, name)}')" for s in
             ("Oil_and_Natural_Gas_Wells", "Natural_Gas_Flaring_Detections", *FACILITY_LAYERS) if has_rows(con, s, name)]
    out["sites"] = " UNION ALL ".join(sites)
    return {k: v for k, v in out.items() if v}


def grid(bounds):
    west, north, cols, rows = roads_sprout.snapped(bounds, PIXEL, ORIGIN)
    target = gdal.GetDriverByName("MEM").Create("", cols, rows, 1, gdal.GDT_Byte)
    target.SetGeoTransform((west, PIXEL, 0, north, 0, -PIXEL))
    target.SetProjection("EPSG:4326")
    return target


def burn(con, query: str, bounds, work: Path) -> np.ndarray:
    src = work / "burn.fgb"
    src.unlink(missing_ok=True)
    target = grid(bounds)
    target.GetRasterBand(1).Fill(0)
    if con.execute(f"SELECT count(*) FROM ({query})").fetchone()[0]:
        con.execute(f"COPY (SELECT 1 AS value, geometry FROM ({query})) TO '{src}' "
                    f"(FORMAT GDAL, DRIVER 'FlatGeobuf', LAYER_CREATION_OPTIONS 'SPATIAL_INDEX=NO')")
        vector = gdal.OpenEx(str(src), gdal.OF_VECTOR)
        gdal.Rasterize(target, vector, options=gdal.RasterizeOptions(
            layers=[vector.GetLayer(0).GetName()], attribute="value", allTouched=True))
        vector = None
    return target.GetRasterBand(1).ReadAsArray().astype(bool)


def near(mask: np.ndarray, sampling: tuple[float, float]) -> dict[int, np.ndarray]:
    """Cells within each distance of a marked cell."""
    if not mask.any():
        return {d: np.zeros_like(mask) for d in DISTANCES_M}
    distance = ndimage.distance_transform_edt(~mask, sampling=sampling).astype(np.float32)
    return {d: distance <= d for d in DISTANCES_M}


def km(con, query: str, bounds) -> float:
    env = "ST_MakeEnvelope({}, {}, {}, {})".format(*bounds)
    return round(con.execute(f"SELECT coalesce(sum(ST_Length_Spheroid(ST_Intersection(geometry, {env}))), 0) / 1e3 "
                             f"FROM ({query}) WHERE ST_Intersects(geometry, {env})").fetchone()[0], 1)


def compare(name: str) -> dict:
    box = load_box(name)
    bounds = box["bounds"]
    con = roads_seed.connect()
    work = DATA / "compare"
    work.mkdir(parents=True, exist_ok=True)
    qs = queries(con, name)
    masks = {k: burn(con, q, bounds, work) for k, q in qs.items()}
    lat = math.radians((bounds[1] + bounds[3]) / 2)
    sampling = (PIXEL * METRES_PER_DEGREE, PIXEL * METRES_PER_DEGREE * math.cos(lat))
    lines = [k for k in ("gem", "gem_operating", "ogim", "osm_oil_gas", "osm_other", "osm_untagged") if k in qs]
    result: dict = {"window": name, "km": {k: km(con, qs[k], bounds) for k in lines},
                    "cells": {k: int(m.sum()) for k, m in masks.items()}, "near": {}}
    pairs = [("gem", "ogim"), ("gem", "osm_oil_gas"), ("gem", "osm_untagged"), ("gem_operating", "ogim"),
             ("ogim", "gem"), ("ogim", "osm_oil_gas"), ("ogim", "osm_untagged"),
             ("osm_oil_gas", "gem"), ("osm_oil_gas", "ogim"), ("osm_untagged", "gem"), ("osm_untagged", "ogim")]
    zones = {}
    for a, b in pairs:
        if a not in masks or b not in masks or not masks[a].any():
            continue
        zones.setdefault(b, near(masks[b], sampling))
        for d in DISTANCES_M:
            share = float((masks[a] & zones[b][d]).sum() / masks[a].sum())
            result["near"][f"{a} within {d} m of {b}"] = {"share": round(share, 3), "km": round(result["km"][a] * share, 1)}
    if "osm_untagged" in masks and masks["osm_untagged"].any():
        marks = np.logical_or.reduce([masks[k] for k in ("gem", "ogim", "osm_oil_gas", "sites") if k in masks])
        zone = near(marks, sampling)
        for d in DISTANCES_M:
            share = float((masks["osm_untagged"] & zone[d]).sum() / masks["osm_untagged"].sum())
            result["near"][f"osm_untagged within {d} m of any oil or gas feature"] = {
                "share": round(share, 3), "km": round(result["km"]["osm_untagged"] * share, 1)}
    result["gem km by status"] = dict(con.execute(
        "SELECT Status, round(sum(ST_Length_Spheroid(ST_Intersection(geometry, ST_MakeEnvelope({}, {}, {}, {})))) / 1e3, 1) "
        "FROM ({}) GROUP BY 1 ORDER BY 2 DESC".format(*bounds, " UNION ALL ".join(
            f"SELECT Status, geometry FROM read_parquet('{path(s, name)}') WHERE geometry IS NOT NULL"
            for s in ("gem_oil", "gem_gas") if has_rows(con, s, name)))).fetchall())
    result["rows"] = {s: con.execute(f"SELECT count(*) FROM read_parquet('{path(s, name)}')").fetchone()[0]
                      for s in COUNTED if path(s, name).exists()}
    if has_rows(con, "Oil_and_Natural_Gas_Wells", name):
        wells = f"read_parquet('{path('Oil_and_Natural_Gas_Wells', name)}')"
        result["wells by status"] = dict(con.execute(
            f"SELECT FAC_STATUS, count(*) FROM {wells} GROUP BY 1 ORDER BY 2 DESC LIMIT 12").fetchall())
        result["wells by type"] = dict(con.execute(
            f"SELECT FAC_TYPE, count(*) FROM {wells} GROUP BY 1 ORDER BY 2 DESC LIMIT 12").fetchall())
    # Each mask as a band, for the imagery renders.
    keys = list(masks)
    target = grid(bounds)
    stack = gdal.GetDriverByName("GTiff").Create(str(work / f"{name}-layers.tif"), target.RasterXSize,
                                                 target.RasterYSize, len(keys), gdal.GDT_Byte, options=["COMPRESS=DEFLATE"])
    stack.SetGeoTransform(target.GetGeoTransform())
    stack.SetProjection("EPSG:4326")
    for i, k in enumerate(keys, 1):
        band = stack.GetRasterBand(i)
        band.WriteArray(masks[k].astype(np.uint8))
        band.SetDescription(k)
    stack = None
    (work / f"{name}.json").write_text(json.dumps(result, indent=1))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=["window"])
    parser.add_argument("name")
    args = parser.parse_args()
    print(json.dumps(compare(args.name), indent=1))


if __name__ == "__main__":
    main()
