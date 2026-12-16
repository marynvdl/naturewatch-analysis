#!/usr/bin/env python3
"""The corrections mask: a frozen snapshot of approved corrections, applied to a shard's local rasters.

  python tiles/corrections.py snapshot --layer cropland --dest data/corrections/cropland/corrections.geojson

`snapshot` reads `layer_corrections` in the app database, read-only, and writes ids, shapes, years and
actions. Notes, photos and people stay in the database. It uses DATABASE_URL, or `--linked` to ask the
Supabase CLI in the app checkout beside this repo. It prints the SHA-256 that the recipe records.

The tile build reads the snapshot the recipe names. Corrections are an overlay: the stored sprout is
never written. How they are applied is in docs/pipelines.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

from osgeo import gdal, ogr, osr  # noqa: E402

gdal.UseExceptions()
ogr.UseExceptions()

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT.parent / "naturewatch-app"
# Warping reads a little past a tile's edge, so a correction this close to a shard counts as touching it.
MARGIN_DEG = 0.01
BLOCK = 4096
SNAPSHOT_SQL = """
select id::text as id, years, action, extensions.st_asgeojson(geom, 15)::json as geometry
from public.layer_corrections
where layer_id = '{layer}' and review_status = 'approved'
order by id
"""

Bounds = tuple[float, float, float, float]


class Correction(NamedTuple):
    id: str
    years: tuple[int, ...]
    action: str
    geometry: ogr.Geometry
    digest: str


# ---- the snapshot ------------------------------------------------------------


def snapshot_text(rows: list[dict]) -> str:
    """GeoJSON with one line per correction. The same rows give the same text in any order."""
    features = [
        {
            "type": "Feature",
            "id": row["id"],
            "properties": {"years": sorted(int(year) for year in row["years"]), "action": row["action"]},
            "geometry": row["geometry"],
        }
        for row in sorted(rows, key=lambda row: row["id"])
    ]
    lines = ",\n".join(json.dumps(feature, sort_keys=True, separators=(",", ":")) for feature in features)
    return '{"type":"FeatureCollection","features":[\n' + lines + "\n]}\n"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_rows(layer: str, linked: bool) -> list[dict]:
    if not layer.replace("-", "").isalnum():
        raise SystemExit(f"not a layer id: {layer}")
    sql = SNAPSHOT_SQL.format(layer=layer)
    if linked:
        run = subprocess.run(
            ["supabase", "db", "query", "--linked", "--output", "json", sql],
            cwd=APP, check=True, text=True, capture_output=True,
        )
        payload = json.loads(run.stdout)
        return payload["rows"] if isinstance(payload, dict) else payload
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set. Export it for this command, or pass --linked. Do not commit it.")
    import psycopg
    from psycopg.rows import dict_row

    try:
        with psycopg.connect(url, application_name="naturewatch-corrections", row_factory=dict_row) as conn:
            conn.read_only = True
            return conn.execute(sql).fetchall()
    except psycopg.Error as exc:
        raise SystemExit(f"database read failed: {str(exc).replace(url, '[redacted]')}") from None


def parse(text: str) -> list[Correction]:
    out = []
    for feature in json.loads(text)["features"]:
        geometry = ogr.CreateGeometryFromJson(json.dumps(feature["geometry"]))
        if geometry is None or geometry.IsEmpty():
            raise ValueError(f"correction {feature['id']} has no shape")
        properties = feature["properties"]
        content = json.dumps([properties["action"], feature["geometry"]], sort_keys=True)
        out.append(
            Correction(feature["id"], tuple(properties["years"]), properties["action"], geometry, sha256(content.encode())[:16])
        )
    return out


def load(path: Path, expected_sha256: str, year: int) -> list[Correction]:
    """The snapshot's corrections for one year. A different file, or an action the mask cannot apply, stops the build."""
    data = path.read_bytes()
    found = sha256(data)
    if found != expected_sha256:
        raise SystemExit(f"{path.name} has SHA-256 {found}, the recipe names {expected_sha256}")
    chosen = [item for item in parse(data.decode()) if year in item.years]
    other = sorted({item.action for item in chosen} - {"remove"})
    if other:
        raise SystemExit(f"the mask applies remove only, and the snapshot has {', '.join(other)} for {year}")
    return chosen


# ---- which corrections matter where --------------------------------------------


def box(bounds: Bounds) -> ogr.Geometry:
    west, south, east, north = bounds
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for lon, lat in ((west, south), (east, south), (east, north), (west, north), (west, south)):
        ring.AddPoint_2D(lon, lat)
    polygon = ogr.Geometry(ogr.wkbPolygon)
    polygon.AddGeometry(ring)
    return polygon


def touching(corrections: list[Correction], bounds: Bounds, margin: float = MARGIN_DEG) -> list[Correction]:
    """Corrections whose shape comes within the margin of the bounds, in degrees."""
    west, south, east, north = bounds
    area = box((west - margin, south - margin, east + margin, north + margin))
    return [item for item in corrections if item.geometry.Intersects(area)]


# ---- the mask --------------------------------------------------------------------


def wgs84() -> osr.SpatialReference:
    spatial = osr.SpatialReference()
    spatial.ImportFromEPSG(4326)
    spatial.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return spatial


def inside(shapes: list[ogr.Geometry], transform: tuple, width: int, height: int, projection: str | None = None, touched: bool = False):
    """Boolean array: the cell's centre is inside a shape, or with `touched` any part of the cell meets it."""
    grid = gdal.GetDriverByName("MEM").Create("", width, height, 1, gdal.GDT_Byte)
    grid.SetGeoTransform(transform)
    grid.SetProjection(projection or wgs84().ExportToWkt())
    vectors = ogr.GetDriverByName("MEM").CreateDataSource("")
    layer = vectors.CreateLayer("mask", osr.SpatialReference(grid.GetProjection()))
    for shape in shapes:
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetGeometry(shape)
        layer.CreateFeature(feature)
    gdal.RasterizeLayer(grid, [1], layer, burn_values=[1], options=["ALL_TOUCHED=TRUE"] if touched else [])
    return grid.GetRasterBand(1).ReadAsArray() == 1


def apply_mask(source: Path, dest: Path, corrections: list[Correction], cropland: int = 1, other: int = 0) -> int:
    """Write `dest`, a copy of `source` with cropland cleared inside the corrections. Returns the pixels changed.

    A pixel is inside when its centre is. Every value but cropland, such as nodata, is left alone.
    Only the windows under the corrections are read, so memory stays small.
    """
    gdal.Translate(
        str(dest), str(source), format="GTiff",
        creationOptions=["TILED=YES", "BLOCKXSIZE=512", "BLOCKYSIZE=512", "COMPRESS=LZW", "NUM_THREADS=ALL_CPUS", "BIGTIFF=IF_SAFER"],
    )
    dataset = gdal.Open(str(dest), gdal.GA_Update)
    band = dataset.GetRasterBand(1)
    left, dx, _, top, _, dy = dataset.GetGeoTransform()
    changed = 0
    for item in corrections:
        west, east, south, north = item.geometry.GetEnvelope()
        x0 = max(0, int((west - left) // dx))
        x1 = min(dataset.RasterXSize, int((east - left) // dx) + 1)
        y0 = max(0, int((north - top) // dy))
        y1 = min(dataset.RasterYSize, int((south - top) // dy) + 1)
        for row in range(y0, y1, BLOCK):
            for col in range(x0, x1, BLOCK):
                width, height = min(BLOCK, x1 - col), min(BLOCK, y1 - row)
                values = band.ReadAsArray(col, row, width, height)
                mask = inside([item.geometry], (left + col * dx, dx, 0, top + row * dy, 0, dy), width, height)
                hit = mask & (values == cropland)
                count = int(hit.sum())
                if count:
                    values[hit] = other
                    band.WriteArray(values, col, row)
                    changed += count
    dataset.FlushCache()
    return changed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("snapshot",))
    parser.add_argument("--layer", default="cropland")
    parser.add_argument("--dest", type=Path, required=True)
    parser.add_argument("--linked", action="store_true", help="read through the Supabase CLI of the app checkout, not DATABASE_URL")
    args = parser.parse_args()
    rows = read_rows(args.layer, args.linked)
    text = snapshot_text(rows)
    args.dest.parent.mkdir(parents=True, exist_ok=True)
    args.dest.write_text(text)
    actions = {action: sum(row["action"] == action for row in rows) for action in sorted({row["action"] for row in rows})}
    print(f"{args.dest}: {len(rows)} approved corrections {actions}, {len(text.encode())} bytes")
    print(f"sha256 {sha256(text.encode())}")


if __name__ == "__main__":
    main()
