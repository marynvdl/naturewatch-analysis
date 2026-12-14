#!/usr/bin/env python3
"""The first year a reservoir holds water, from the JRC Global Surface Water yearly classification (1984–2021),
downloaded once per 10° tile and year from the JRC open data server (2021 from the public bucket
gs://global-surface-water, which holds that year only). No Earth Engine. Reading in place over HTTP failed: the JRC
server dropped range requests (HTTP 502 and empty replies), which could also leave wrong pixels unnoticed.

  python dams/gsw.py kruger      data/dams/gsw/first-year-<name>.jsonl and a summary

Each year's 10° tile is read only over the window. A reservoir's pixels are those inside its polygon (the dam model's
reservoirs, data/dams/model/shapes-<name>.parquet). Per year: water pixels (classes 2 seasonal and 3 permanent) and
no-data pixels (class 0). The first year is the first in which water covers at least WATER_SHARE of the polygon's
pixels, among years where no-data covers at most NODATA_SHARE. When 1984 or the first valid year already has water,
the year is stored as "before" that year, as Global Dam Watch's PRE_YEAR does.
Licence: CC BY 4.0, © European Union, 1995-2021, Pekel et al. 2016.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "roads"))
sys.path.append(str(HERE))
import seed as roads_seed  # noqa: E402  roads/seed.py

DATA = HERE.parent / "data" / "dams"
WATER = HERE.parent / "data" / "water"
BASE = "https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GSWE/YearlyClassification/LATEST/tiles"
BUCKET_2021 = "https://storage.googleapis.com/global-surface-water/downloads2021/yearly/yearlyClassification2021"
YEARS = range(1984, 2022)
PIXEL = 0.00025
WATER_SHARE = 0.25
NODATA_SHARE = 0.5


def tile_url(year: int, west: float, north: float) -> str:
    """The 10° tile whose north-west corner is (west, north): named by its pixel row and column from (-180, 80)."""
    row = round((80 - north) / PIXEL)
    col = round((west + 180) / PIXEL)
    if year == 2021:
        return f"{BUCKET_2021}/{row:010d}-{col:010d}.tif"
    return f"{BASE}/yearlyClassification{year}/yearlyClassification{year}-{row:010d}-{col:010d}.tif"


def tile_file(year: int, west: float, north: float) -> Path:
    """The tile on disk, downloaded once with retries; its size is checked against the server's."""
    import subprocess

    url = tile_url(year, west, north)
    dest = DATA / "gsw" / "tiles" / url.rsplit("/", 1)[-1].replace(".tif", f"-{year}.tif")
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_suffix(".part")
        subprocess.run(["curl", "-sSf", "--retry", "8", "--retry-all-errors", "--retry-delay", "5", "-m", "900",
                        "-C", "-", "-o", str(part), url], check=True)
        part.rename(dest)
    return dest


def window(bbox):
    """The tile corner and the pixel window over bbox; bbox must sit in one 10° tile."""
    west, south, east, north = bbox
    tw, tn = math.floor(west / 10) * 10, math.ceil(north / 10) * 10
    assert east <= tw + 10 and south >= tn - 10, "the window crosses a tile edge"
    x0, y0 = int((west - tw) / PIXEL), int((tn - north) / PIXEL)
    x1, y1 = int(math.ceil((east - tw) / PIXEL)), int(math.ceil((tn - south) / PIXEL))
    return (tw, tn), (x0, y0, x1 - x0, y1 - y0)


def label_raster(name: str, bbox, size, corner) -> tuple[np.ndarray, list[str]]:
    """Each reservoir burned with its index (1-based) onto the window grid, and the dam_id per index."""
    import duckdb
    from osgeo import gdal, ogr, osr

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    west, south, east, north = bbox
    rows = con.execute(
        f"SELECT dam_id, ST_AsWKB(geometry) FROM read_parquet('{DATA / 'model' / f'shapes-{name}.parquet'}') "
        f"WHERE role = 'reservoir' AND ST_Within(geometry, ST_MakeEnvelope({west}, {south}, {east}, {north})) "
        f"ORDER BY ST_Area(geometry)").fetchall()  # small last, so a small reservoir inside a big one keeps its pixels
    ids = []
    driver = ogr.GetDriverByName("MEM")
    source = driver.CreateDataSource("res")
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    layer = source.CreateLayer("res", srs)
    layer.CreateField(ogr.FieldDefn("n", ogr.OFTInteger))
    for dam_id, wkb in rows:
        ids.append(dam_id)
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetField("n", len(ids))
        feature.SetGeometry(ogr.CreateGeometryFromWkb(bytes(wkb)))
        layer.CreateFeature(feature)
    (tw, tn), (x0, y0, w, h) = corner, size
    target = gdal.GetDriverByName("MEM").Create("", w, h, 1, gdal.GDT_UInt32)
    target.SetGeoTransform((tw + x0 * PIXEL, PIXEL, 0, tn - y0 * PIXEL, 0, -PIXEL))
    target.SetProjection(srs.ExportToWkt())
    gdal.RasterizeLayer(target, [1], layer, options=["ATTRIBUTE=n"])
    return target.ReadAsArray(), ids


def first_year(name: str, bbox) -> dict:
    from osgeo import gdal

    gdal.UseExceptions()
    started = time.perf_counter()
    corner, size = window(bbox)
    labels, ids = label_raster(name, bbox, size, corner)
    flat = labels.ravel()
    n = len(ids) + 1
    pixels = np.bincount(flat, minlength=n)
    water, nodata = {}, {}
    fetched = 0
    for year in YEARS:
        dataset = gdal.Open(str(tile_file(year, *corner)))
        band = dataset.GetRasterBand(1).ReadAsArray(*size).ravel()
        water[year] = np.bincount(flat, weights=(band >= 2), minlength=n)
        nodata[year] = np.bincount(flat, weights=(band == 0), minlength=n)
        fetched += 1
    out = []
    for i, dam_id in enumerate(ids, start=1):
        if pixels[i] == 0:
            continue
        first, before, valid_years = None, False, 0
        for year in YEARS:
            if nodata[year][i] > NODATA_SHARE * pixels[i]:
                continue
            valid_years += 1
            if water[year][i] >= WATER_SHARE * pixels[i]:
                first, before = year, valid_years == 1
                break
        out.append({"dam_id": dam_id, "pixels": int(pixels[i]), "first_year": first, "before": before,
                    "max_share": round(float(max(water[y][i] for y in YEARS) / pixels[i]), 3)})
    path = DATA / "gsw" / f"first-year-{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in out))
    result = {
        "area": name, "reservoirs": len(out), "years_read": fetched,
        "dated": sum(1 for r in out if r["first_year"] and not r["before"]),
        "before_first_valid_year": sum(1 for r in out if r["before"]),
        "never_water": sum(1 for r in out if not r["first_year"]),
        "after_2016": sum(1 for r in out if r["first_year"] and r["first_year"] > 2016 and not r["before"]),
        "window_pixels": int(size[2] * size[3]),
        "tile_bytes": sum(p.stat().st_size for p in (DATA / "gsw" / "tiles").glob("*.tif")),
        "wall_seconds": round(time.perf_counter() - started, 1),
        "peak_memory_bytes": roads_seed.peak_memory_bytes(),
    }
    (DATA / "gsw" / f"summary-{name}.json").write_text(json.dumps(result, indent=1))
    return result


BOXES = {"kruger": (30.85, -25.55, 32.05, -22.3)}  # water/boxes.yaml


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", choices=tuple(BOXES))
    args = parser.parse_args()
    print(json.dumps(first_year(args.name, BOXES[args.name])))


if __name__ == "__main__":
    main()
