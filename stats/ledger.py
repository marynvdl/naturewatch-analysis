#!/usr/bin/env python3
"""The Stats Ledger sample (Stats Ledger task 03). Laptop only.

Each sprout is tallied once onto cells of the sprout grid. A cell's band is the sum of
(WGS84 spheroidal pixel area x the pixel's value for that band), in km2. A place's cover lists
the cells fully inside it (interior) and the cells its edge crosses (rim). A stat is the
interior cells' tally plus the rim cells counted at full resolution with
area-weighted-spheroid-v1, so the cost follows the perimeter, not the area.

  python stats/ledger.py places     # boundaries, read-only, through the app's Supabase CLI
  python stats/ledger.py fetch      # the windows and the South Africa cropland into data/ledger-sample/
  python stats/ledger.py cropland   # the 941 places against the 22 October 2026 run
  python stats/ledger.py windows    # every column and cell size, checked against a direct count

Nothing is written to the bucket or the database. Reads from the bucket use a gcloud access token
held in GDAL_HTTP_HEADERS for the process; it is never printed or stored.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import os
import resource
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
import shapely
import yaml
from exactextract import exact_extract
from exactextract.feature import JSONFeatureSource
from exactextract.raster import NumPyRasterSource
from osgeo import gdal
from shapely.geometry import MultiPolygon, Polygon, box, mapping

gdal.UseExceptions()

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT.parent / "naturewatch-app"
RECIPES = ROOT / "cookbook" / "recipes"
DATA = ROOT / "data" / "ledger-sample"


def _module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


cropland = _module("stats_cropland", ROOT / "stats" / "cropland.py")
corrections = _module("tiles_corrections", ROOT / "tiles" / "corrections.py")

PIXEL = 0.00025
ORIGIN_X, ORIGIN_Y = -180.0, 90.0
CELL_SIZES = (0.01, 0.02, 0.05)
PIECE_DEG = 1.0
VERTEX_CAP = 100_000  # naturewatch-app supabase/check_boundaries.py
STRIP_ROWS = 1000
# A ledger figure matches a full-resolution count within this many km2, or this share, whichever is larger.
TOLERANCE_KM2 = 0.01
TOLERANCE_SHARE = 1e-5
CROP_YEARS = tuple(range(2015, 2025))
METHOD_ID = cropland.METHOD_ID


@dataclass(frozen=True)
class Window:
    name: str
    west: float
    south: float
    east: float
    north: float

    @property
    def bounds(self):
        return self.west, self.south, self.east, self.north


# Chosen with the user on 19 December 2026. Tanzania reaches 10.5 S so it crosses a 10 degree block edge.
WINDOWS = (
    Window("kruger-south", 31.0, -26.0, 32.0, -25.0),
    Window("selous-nyerere", 37.5, -10.5, 38.5, -7.5),
    Window("niger-delta", 6.0, 4.5, 7.0, 5.5),
)


# ---- the grid -------------------------------------------------------------------


def to_px(value: float) -> int:
    px = round(value / PIXEL)
    if abs(px * PIXEL - value) > 1e-9:
        raise ValueError(f"{value} is not on the 0.00025 degree grid")
    return px


def pixel_row(lat: float) -> int:
    return to_px(ORIGIN_Y - lat)


def pixel_col(lon: float) -> int:
    return to_px(lon - ORIGIN_X)


def cell_pixels(cell_deg: float) -> int:
    k = to_px(cell_deg)
    if to_px(PIECE_DEG) % k:
        raise ValueError(f"a {cell_deg} degree cell does not divide the 1 degree pieces")
    return k


_ROW_AREA: dict[int, float] = {}


def row_areas(row0: int, rows: int) -> np.ndarray:
    """km2 of one pixel in each global pixel row, the same formula as the 22 October 2026 run."""
    out = np.empty(rows, dtype=np.float64)
    for i in range(rows):
        row = row0 + i
        area = _ROW_AREA.get(row)
        if area is None:
            north = ORIGIN_Y - row * PIXEL
            area = _ROW_AREA[row] = cropland.pixel_area_km2(PIXEL, north - PIXEL, north)
        out[i] = area
    return out


# ---- columns --------------------------------------------------------------------

BandFn = Callable[[dict], np.ndarray]
# fix(values, inside an add, inside a remove) -> values: how a column's corrections change its first input.
FixFn = Callable[[np.ndarray, np.ndarray, np.ndarray], np.ndarray]
# Band index of every pixel, len(bands) where no band counts it. Only for bands that are 0/1 and never overlap.
ClassFn = Callable[[dict], np.ndarray]
# A mines pixel an `add` correction marks. No source uses this bit (recipe `sprout.bands.sources`).
MINE_ADDED = 128


@dataclass(frozen=True)
class Column:
    """One sprout and period: the rasters it reads and the ledger bands made from them."""

    id: str
    sources: dict  # input name -> (gs path, band index) or ("hansen", layer)
    bands: tuple  # (band name, fn(inputs) -> weight per pixel)
    fixes_year: int | None = None  # cropland: only the corrections for this year apply
    corrections: str | None = None  # the recipe whose `corrections` block names the snapshot
    fix: FixFn | None = None
    actions: tuple = ("remove",)  # the correction actions the column can apply
    classes: ClassFn | None = None  # the same counts as `bands`, sorted in one pass (`tally`)


def load(name: str) -> dict:
    return yaml.safe_load((RECIPES / f"{name}.yaml").read_text())


def vrt_of(recipe: dict) -> str:
    sprout = recipe["sprout"]
    path = sprout["path"]
    if path.endswith(".vrt"):
        return path
    return path + sprout.get("vrt", sprout["id"].rsplit("-v", 1)[0] + ".vrt")


def equal(value: int) -> BandFn:
    return lambda x: x["v"] == value


def crop_column(year: int) -> Column:
    name = f"cropland-{year}-v4"
    recipe = load(name)
    values = recipe["sprout"]["values"]
    crop, nodata = int(values["cropland"]), int(values["nodata"])
    other = int(values.get("not_cropland", 0))

    def clear(v, _add, remove):
        # As the tiles: a `remove` clears cropland. Nodata stays nodata.
        return np.where(remove & (v == crop), other, v).astype(v.dtype)

    return Column(
        recipe["sprout"]["id"],
        {"v": (recipe["sprout"]["path"], 1)},
        (("valid", lambda x: x["v"] != nodata), ("crops", equal(crop))),
        fixes_year=year, corrections=name, fix=clear,
    )


def buildings_column() -> Column:
    recipe = load("buildings-2023-v2")
    share = recipe["sprout"]["bands"]["share"]
    scale, nodata = float(share["scale"]), int(share["nodata"])
    return Column(
        recipe["sprout"]["id"],
        {"v": (vrt_of(recipe), 1)},
        (
            ("valid", lambda x: x["v"] != nodata),
            ("built", lambda x: np.where(x["v"] == nodata, 0.0, x["v"] / scale)),
        ),
    )


def kind_column(name: str) -> Column:
    """One band per kind of the sprout's first band. Value 0 is none."""
    recipe = load(name)
    first, kinds = next(iter(recipe["sprout"]["bands"].items()))
    named = [(int(value), label) for value, label in kinds.items() if int(value) != 0]
    values = [value for value, _ in named]
    bands = tuple((f"{first}_{label}", equal(value)) for value, label in named)
    lut = np.full(256, len(values), dtype=np.int64)
    lut[values] = np.arange(len(values))
    return Column(recipe["sprout"]["id"], {"v": (vrt_of(recipe), 1)}, bands, classes=lambda x: lut[x["v"]])


def mark_any(v, add, remove):
    """An `add` marks a pixel, a `remove` clears it, and `remove` wins where both meet."""
    v = np.where(add & (v == 0), MINE_ADDED, v)
    return np.where(remove, 0, v).astype(v.dtype)


def any_column(name: str) -> Column:
    """One band where the first band is not 0 (mines and pipelines: any source).

    With a `corrections` block in the recipe, every approved correction applies whatever its years: the band has no year.
    """
    recipe = load(name)
    fixes = {"corrections": name, "fix": mark_any, "actions": ("add", "remove")} if "corrections" in recipe else {}
    return Column(recipe["sprout"]["id"], {"v": (vrt_of(recipe), 1)}, (("any", lambda x: x["v"] != 0),), **fixes)


def column_fixes(column: Column, text: str, expected_sha256: str) -> list:
    """The column's corrections from a snapshot's text, after its SHA-256 is checked."""
    found = corrections.sha256(text.encode())
    if found != expected_sha256:
        raise SystemExit(f"{column.id}: the snapshot has SHA-256 {found}, the recipe names {expected_sha256}")
    chosen = [item for item in corrections.parse(text) if column.fixes_year is None or column.fixes_year in item.years]
    other = sorted({item.action for item in chosen} - set(column.actions))
    if other:
        raise SystemExit(f"{column.id} applies {', '.join(column.actions)} only, and the snapshot has {', '.join(other)}")
    return chosen


def hansen_column() -> Column:
    recipe = load("hansen-gfc-2025-v1")
    threshold = int(recipe["loss"]["treecover_threshold_percent"])
    values = recipe["seed"]["layers"]["lossyear"]["values"]
    first, last = int(values["first_year"]), int(values["last_year"])

    def lost(code: int) -> BandFn:
        return lambda x: (x["loss"] == code) & (x["cover"] >= threshold)

    bands = tuple((f"loss_{year}", lost(year - 2000)) for year in range(first, last + 1))
    lut = np.full(256, len(bands), dtype=np.int64)
    lut[first - 2000:last - 2000 + 1] = np.arange(len(bands))

    def classes(x):
        return np.where(x["cover"] >= threshold, lut[x["loss"]], len(bands))

    return Column(recipe["id"], {"loss": ("hansen", "lossyear"), "cover": ("hansen", "treecover2000")}, bands,
                  classes=classes)


KIND_RECIPES = (
    "roads-2026-10-v1",
    "railways-2026-10-v1",
    "power-lines-2026-10-v1",
    "power-sites-2026-10-v1",
    "water-works-2026-10-v1",
    "dams-2026-10-v3",
    "oil-gas-sites-2026-10-v1",
)
ANY_RECIPES = ("mines-2026-10-v1", "pipelines-2026-10-v1")


def all_columns() -> list[Column]:
    cols = [crop_column(year) for year in CROP_YEARS]
    cols.append(buildings_column())
    cols += [kind_column(name) for name in KIND_RECIPES]
    cols += [any_column(name) for name in ANY_RECIPES]
    cols.append(hansen_column())
    return cols


PRESSURE_RECIPE = "pressure-2015-2025-v1"


def pressure_column(year: int) -> Column:
    """The dominant pressure of one year (task 07): one band a class, read from the sprout's band for the year.

    Not in all_columns(): the task 05 run counted those 21, and this column is counted on its own."""
    recipe = load(PRESSURE_RECIPE)
    first, last = recipe["years"]["first"], recipe["years"]["last"]
    if not first <= year <= last:
        raise ValueError(f"no dominant pressure for {year}")
    classes = sorted((int(code), name) for code, name in recipe["classes"].items())
    lut = np.full(256, len(classes), dtype=np.int64)
    for index, (code, _name) in enumerate(classes):
        lut[code] = index
    bands = tuple((name, equal(code)) for code, name in classes)
    return Column(f"pressure-{year}-v1", {"v": (vrt_of(recipe), year - first + 1)}, bands, classes=lambda x: lut[x["v"]])


# ---- reading --------------------------------------------------------------------


def authorize() -> None:
    """Let GDAL read the private bucket with a short-lived gcloud token, kept in this process only."""
    if os.environ.get("GDAL_HTTP_HEADERS"):
        return
    token = subprocess.run(["gcloud", "auth", "print-access-token"], check=True, text=True, capture_output=True).stdout.strip()
    gdal.SetConfigOption("GDAL_HTTP_HEADERS", f"Authorization: Bearer {token}")
    gdal.SetConfigOption("GS_NO_SIGN_REQUEST", "YES")


def vsi(gs_path: str) -> str:
    return "/vsigs/" + gs_path[len("gs://"):]


def hansen_tile(north: int, west: int) -> str:
    """Hansen names a tile by its north-west corner: 10N_010E covers 0 to 10 N, 10 to 20 E."""
    return f"{abs(north):02d}{'N' if north >= 0 else 'S'}_{abs(west):03d}{'E' if west >= 0 else 'W'}"


def hansen_tiles(bounds) -> list[str]:
    west, south, east, north = bounds
    tiles = []
    top = math.ceil(north / 10) * 10
    while top > south:
        left = math.floor(west / 10) * 10
        while left < east:
            tiles.append(hansen_tile(top, left))
            left += 10
        top -= 10
    return tiles


def hansen_sources(layer: str, bounds) -> list[str]:
    recipe = load("hansen-gfc-2025-v1")
    seed = recipe["seed"]
    paths = [vsi(seed["path"] + seed["object"].format(layer=layer, tile=tile)) for tile in hansen_tiles(bounds)]
    # Since v1.12 the publisher leaves out lossyear tiles without loss. A missing tile reads as 0.
    return [path for path in paths if gdal.VSIStatL(path) is not None]


def fetch_window(source, bounds, dest: Path) -> int:
    """Copy one input over the bounds to a local GeoTIFF. Returns its bytes."""
    if dest.exists():
        return dest.stat().st_size
    dest.parent.mkdir(parents=True, exist_ok=True)
    west, south, east, north = bounds
    if source[0] == "hansen":
        paths = hansen_sources(source[1], bounds)
        if not paths:
            raise SystemExit(f"no Hansen {source[1]} tile under {bounds}")
        src = gdal.BuildVRT("", paths, outputBounds=(west, south, east, north), xRes=PIXEL, yRes=PIXEL)
        band = 1
    else:
        src = gdal.Open(vsi(source[0]))
        band = source[1]
    gdal.Translate(
        str(dest), src, projWin=(west, north, east, south), bandList=[band],
        creationOptions=["TILED=YES", "BLOCKXSIZE=512", "BLOCKYSIZE=512", "COMPRESS=DEFLATE", "NUM_THREADS=ALL_CPUS", "BIGTIFF=IF_SAFER"],
    )
    return dest.stat().st_size


class Reader:
    """Reads a column's inputs from local copies by global pixel rows and columns."""

    def __init__(self, column: Column, files: dict, fixes: list | None = None):
        self.column = column
        self.sets = {}
        for name, path in files.items():
            ds = gdal.Open(str(path))
            left, dx, _, top, _, dy = ds.GetGeoTransform()
            if abs(dx - PIXEL) > 1e-12 or abs(dy + PIXEL) > 1e-12:
                raise ValueError(f"{path} is not on the sprout grid")
            self.sets[name] = (ds, pixel_row(top), pixel_col(left))
        self.fixes = fixes or []

    def extent(self):
        ds, row0, col0 = next(iter(self.sets.values()))
        return row0, col0, ds.RasterYSize, ds.RasterXSize

    def read(self, row0: int, col0: int, rows: int, cols: int) -> dict:
        out = {}
        for name, (ds, r0, c0) in self.sets.items():
            if row0 < r0 or col0 < c0 or row0 + rows > r0 + ds.RasterYSize or col0 + cols > c0 + ds.RasterXSize:
                raise ValueError(f"{self.column.id} {name}: read outside the local copy")
            out[name] = ds.GetRasterBand(1).ReadAsArray(col0 - c0, row0 - r0, cols, rows)
        if self.fixes:
            west = ORIGIN_X + col0 * PIXEL
            north = ORIGIN_Y - row0 * PIXEL
            here = corrections.touching(self.fixes, (west, north - rows * PIXEL, west + cols * PIXEL, north), margin=0.0)
            if here:
                transform = (west, PIXEL, 0, north, 0, -PIXEL)
                masks = {}
                for action in ("add", "remove"):
                    shapes = [item.geometry for item in here if item.action == action]
                    masks[action] = corrections.inside(shapes, transform, cols, rows) if shapes else np.zeros((rows, cols), bool)
                out["v"] = self.column.fix(out["v"], masks["add"], masks["remove"])
        return out


# ---- tallies --------------------------------------------------------------------


def tally(reader: Reader, k: int) -> tuple[np.ndarray, int, int]:
    """Cell sums of every band over the reader's extent. Returns (bands x cell rows x cell cols, cell row0, cell col0)."""
    row0, col0, rows, cols = reader.extent()
    if row0 % k or col0 % k or rows % k or cols % k:
        raise ValueError("the local copy is not on the cell grid")
    bands = reader.column.bands
    ncr, ncc = rows // k, cols // k
    out = np.zeros((len(bands), ncr, ncc), dtype=np.float64)
    step = max(1, STRIP_ROWS // k)
    for cr in range(0, ncr, step):
        take = min(step, ncr - cr)
        values = reader.read(row0 + cr * k, col0, take * k, cols)
        areas = row_areas(row0 + cr * k, take * k)
        if reader.column.classes is not None:
            out[:, cr:cr + take, :] = sorted_cells(reader.column.classes(values), len(bands), areas, take, k, ncc)
            continue
        for i, (_name, fn) in enumerate(bands):
            weight = np.asarray(fn(values), dtype=np.float64)
            # Area is constant along a row: sum each row within each cell, then weight the rows.
            per_row = weight.reshape(take * k, ncc, k).sum(axis=2) * areas[:, None]
            out[i, cr:cr + take, :] = per_row.reshape(take, k, ncc).sum(axis=1)
    return out, row0 // k, col0 // k


def sorted_cells(classes: np.ndarray, nb: int, areas: np.ndarray, take: int, k: int, ncc: int) -> np.ndarray:
    """Cell sums of one strip from each pixel's band index: one pass over the pixels a band counts."""
    flat = classes.ravel()
    hit = np.flatnonzero(flat != nb)
    rows, cols = np.divmod(hit, classes.shape[1])
    cell = (rows // k) * ncc + cols // k
    weight = areas[rows]
    sums = np.bincount(flat[hit] * (take * ncc) + cell, weights=weight, minlength=nb * take * ncc)
    return sums.reshape(nb, take, ncc)


def write_tally(values: np.ndarray, cell_row0: int, cell_col0: int, k: int, names, dest: Path, dtype: str) -> int:
    """A multi-band COG of the tally. Returns its bytes."""
    gdal_type = gdal.GDT_Float32 if dtype == "float32" else gdal.GDT_Float64
    nb, h, w = values.shape
    mem = gdal.GetDriverByName("MEM").Create("", w, h, nb, gdal_type)
    size = k * PIXEL
    mem.SetGeoTransform((ORIGIN_X + cell_col0 * size, size, 0, ORIGIN_Y - cell_row0 * size, 0, -size))
    mem.SetProjection(corrections.wgs84().ExportToWkt())
    for i, name in enumerate(names):
        band = mem.GetRasterBand(i + 1)
        band.SetDescription(name)
        band.WriteArray(values[i].astype(dtype))
    dest.parent.mkdir(parents=True, exist_ok=True)
    gdal.GetDriverByName("COG").CreateCopy(str(dest), mem, options=["COMPRESS=DEFLATE", "PREDICTOR=YES", "BLOCKSIZE=512", "OVERVIEWS=NONE"])
    return dest.stat().st_size


# ---- covers ---------------------------------------------------------------------


def polygonal(geom) -> MultiPolygon | None:
    if geom is None or geom.is_empty:
        return None
    if not geom.is_valid:
        geom = shapely.make_valid(geom)
    parts = [g for g in getattr(geom, "geoms", [geom]) if isinstance(g, (Polygon, MultiPolygon)) and not g.is_empty]
    polys = []
    for part in parts:
        polys += list(part.geoms) if isinstance(part, MultiPolygon) else [part]
    polys = [p for p in polys if p.area > 0]
    return MultiPolygon(polys) if polys else None


def pieces(geom, bounds=None):
    """The shape cut into 1 degree pieces on the grid, clipped to bounds when given."""
    west, south, east, north = geom.bounds
    if bounds is not None:
        west, south = max(west, bounds[0]), max(south, bounds[1])
        east, north = min(east, bounds[2]), min(north, bounds[3])
    # Within the world: a shape stored a hair past 180 or 90 must not cut a piece off the grid.
    west, south, east, north = max(west, -180), max(south, -90), min(east, 180), min(north, 90)
    for top in range(math.ceil(north), math.floor(south), -1):
        for left in range(math.floor(west), math.ceil(east)):
            cell = box(left, top - 1, left + 1, top)
            if bounds is not None:
                cell = cell.intersection(box(*bounds))
                if cell.is_empty or cell.area == 0:
                    continue
            part = polygonal(shapely.intersection(geom, cell))
            if part is not None:
                yield cell.bounds, part


@dataclass
class Cover:
    k: int
    interior: np.ndarray  # (n, 2) global cell row, col
    rim: np.ndarray  # (n, 2)
    rim_parts: list = field(default_factory=list)  # (cell row, cell col, shape inside the cell)


def cover(geom, k: int, bounds=None) -> Cover:
    size = k * PIXEL
    interior, rim, rim_parts = [], [], []
    for piece_bounds, part in pieces(geom, bounds):
        shapely.prepare(part)
        # Only the cells under the part's box, inside the piece.
        west, south, east, north = part.bounds
        r0 = max(pixel_row(piece_bounds[3]) // k, math.floor((ORIGIN_Y - north) / size))
        r1 = min(pixel_row(piece_bounds[1]) // k, math.ceil((ORIGIN_Y - south) / size))
        c0 = max(pixel_col(piece_bounds[0]) // k, math.floor((west - ORIGIN_X) / size))
        c1 = min(pixel_col(piece_bounds[2]) // k, math.ceil((east - ORIGIN_X) / size))
        rows, cols = np.meshgrid(np.arange(r0, r1), np.arange(c0, c1), indexing="ij")
        rows, cols = rows.ravel(), cols.ravel()
        wests = ORIGIN_X + cols * size
        norths = ORIGIN_Y - rows * size
        cells = shapely.box(wests, norths - size, wests + size, norths)
        inside = shapely.contains(part, cells)
        hit = shapely.intersects(part, cells) & ~inside
        if hit.any():
            touch = shapely.touches(part, cells[hit])
            edge = np.flatnonzero(hit)[~touch]
            shapes = shapely.intersection(part, cells[edge])
            for idx, shape in zip(edge, shapes):
                shape = polygonal(shape)
                if shape is not None:
                    rim.append((rows[idx], cols[idx]))
                    rim_parts.append((int(rows[idx]), int(cols[idx]), shape))
        interior.extend(zip(rows[inside], cols[inside]))
    return Cover(k, np.array(interior, dtype=np.int64).reshape(-1, 2), np.array(rim, dtype=np.int64).reshape(-1, 2), rim_parts)


def write_cover(path: Path, boundary_id: str, version: int, cov: Cover) -> int:
    import pyarrow as pa
    import pyarrow.parquet as pq

    n_in, n_rim = len(cov.interior), len(cov.rim)
    cells = np.concatenate([cov.interior, cov.rim]) if n_in + n_rim else np.zeros((0, 2), dtype=np.int64)
    table = pa.table({
        "boundary_id": pa.array([boundary_id] * (n_in + n_rim)),
        "version": pa.array([version] * (n_in + n_rim), pa.int32()),
        "cell_row": pa.array(cells[:, 0].astype(np.int32)),
        "cell_col": pa.array(cells[:, 1].astype(np.int32)),
        "rim": pa.array([False] * n_in + [True] * n_rim),
    })
    path.parent.mkdir(parents=True, exist_ok=True)
    # Through a file handle: GDAL's own Arrow has registered the local file system already.
    with open(path, "wb") as handle:
        pq.write_table(table, handle, compression="zstd")
    return path.stat().st_size


def reverse_index(covers: dict) -> dict:
    """Cell -> the boundaries whose cover touches it."""
    index: dict = {}
    for boundary_id, cov in covers.items():
        for row, col in np.concatenate([cov.interior, cov.rim]):
            index.setdefault((int(row), int(col)), set()).add(boundary_id)
    return index


# ---- counting ---------------------------------------------------------------------


def weighted_sums(reader: Reader, shapes, row0: int, col0: int, rows: int, cols: int) -> np.ndarray:
    """Area-weighted sums of every band inside the shapes, over one pixel window."""
    bands = reader.column.bands
    total = np.zeros(len(bands), dtype=np.float64)
    shapes = [s for s in shapes if s is not None]
    if not shapes:
        return total
    values = reader.read(row0, col0, rows, cols)
    west = ORIGIN_X + col0 * PIXEL
    north = ORIGIN_Y - row0 * PIXEL
    dummy = NumPyRasterSource(np.zeros((rows, cols), dtype=np.uint8), west, north - rows * PIXEL, west + cols * PIXEL, north)
    features = JSONFeatureSource([{"type": "Feature", "properties": {}, "geometry": mapping(s)} for s in shapes])
    ids, cover_parts = [], []
    for feature in exact_extract(dummy, features, ["cell_id", "coverage"]):
        ids.append(np.asarray(feature["properties"]["cell_id"], dtype=np.int64))
        cover_parts.append(np.asarray(feature["properties"]["coverage"], dtype=np.float64))
    ids, coverage = np.concatenate(ids), np.concatenate(cover_parts)
    if not len(ids):
        return total
    r, c = np.divmod(ids, cols)
    weight = coverage * row_areas(row0, rows)[r]
    picked = {name: array[r, c] for name, array in values.items()}
    for i, (_name, fn) in enumerate(bands):
        total[i] = float(np.sum(weight * np.asarray(fn(picked), dtype=np.float64)))
    return total


def rim_pass(reader: Reader, cov: Cover) -> tuple[np.ndarray, int]:
    """Rim cells counted at full resolution, one exactextract call per 1 degree piece. Returns sums and pixels read."""
    k = cov.k
    total = np.zeros(len(reader.column.bands), dtype=np.float64)
    groups: dict = {}
    per_piece = to_px(PIECE_DEG) // k
    for row, col, shape in cov.rim_parts:
        groups.setdefault((row // per_piece, col // per_piece), []).append((row, col, shape))
    pixels = 0
    for items in groups.values():
        rows = [r for r, _, _ in items]
        cols = [c for _, c, _ in items]
        r0, r1, c0, c1 = min(rows), max(rows) + 1, min(cols), max(cols) + 1
        total += weighted_sums(reader, [s for _, _, s in items], r0 * k, c0 * k, (r1 - r0) * k, (c1 - c0) * k)
        pixels += len(items) * k * k
    return total, pixels


def interior_sum(values: np.ndarray, cell_row0: int, cell_col0: int, cov: Cover) -> np.ndarray:
    if not len(cov.interior):
        return np.zeros(values.shape[0], dtype=np.float64)
    r = cov.interior[:, 0] - cell_row0
    c = cov.interior[:, 1] - cell_col0
    if r.min() < 0 or c.min() < 0 or r.max() >= values.shape[1] or c.max() >= values.shape[2]:
        raise ValueError("a cover cell is outside the tally")
    return values[:, r, c].sum(axis=1)


def ledger_count(reader: Reader, tallied, cov: Cover) -> tuple[np.ndarray, int]:
    values, cell_row0, cell_col0 = tallied
    rim, pixels = rim_pass(reader, cov)
    return interior_sum(values, cell_row0, cell_col0, cov) + rim, pixels


def direct_count(reader: Reader, geom, bounds=None) -> np.ndarray:
    """The full-resolution count with no cells: every pixel of the shape, in strips of each 1 degree piece."""
    total = np.zeros(len(reader.column.bands), dtype=np.float64)
    for piece_bounds, part in pieces(geom, bounds):
        west, south, east, north = part.bounds
        r0 = max(pixel_row(piece_bounds[3]), math.floor((ORIGIN_Y - north) / PIXEL))
        r1 = min(pixel_row(piece_bounds[1]), math.ceil((ORIGIN_Y - south) / PIXEL))
        c0 = max(pixel_col(piece_bounds[0]), math.floor((west - ORIGIN_X) / PIXEL))
        c1 = min(pixel_col(piece_bounds[2]), math.ceil((east - ORIGIN_X) / PIXEL))
        west, east = ORIGIN_X + c0 * PIXEL, ORIGIN_X + c1 * PIXEL
        for top in range(r0, r1, STRIP_ROWS):
            bottom = min(r1, top + STRIP_ROWS)
            strip = box(west, ORIGIN_Y - bottom * PIXEL, east, ORIGIN_Y - top * PIXEL)
            shape = polygonal(shapely.intersection(part, strip))
            total += weighted_sums(reader, [shape], top, c0, bottom - top, c1 - c0)
    return total


def agrees(ledger: float, direct: float) -> bool:
    return abs(ledger - direct) <= max(TOLERANCE_KM2, TOLERANCE_SHARE * max(abs(ledger), abs(direct)))


# ---- places ---------------------------------------------------------------------

STORED_SQL = """
select b.place_id::text as place_id, b.id::text as boundary_id, p.name, b.area_km2, b.version_number,
  max(s.value) filter (where s.stat_id = 'crops_area') as crops_area,
  max(s.value) filter (where s.stat_id = 'crops_percent') as crops_percent,
  max(s.value) filter (where s.stat_id = 'valid_coverage') as valid_coverage,
  encode(extensions.ST_AsBinary(extensions.ST_Multi(extensions.ST_CollectionExtract(extensions.ST_MakeValid(b.geom), 3))), 'hex') as wkb
from public.place_stats s
join public.place_boundaries b on b.id = s.boundary_id
join public.places p on p.id = b.place_id
where s.sprout_id = 'cropland-2024-v1'
group by b.id, p.name
order by b.area_km2
"""

# Current eligible boundaries under the cap whose box meets the window, clipped to it.
WINDOW_SQL = """
with vc as (
  select distinct on (boundary_id) boundary_id, measured_value
  from public.boundary_checks where check_id = 'vertex_count'
  order by boundary_id, checked_at desc
)
select b.place_id::text as place_id, b.id::text as boundary_id, p.name, p.place_type_id, b.version_number,
  vc.measured_value as vertices,
  encode(extensions.ST_AsBinary(extensions.ST_CollectionExtract(extensions.ST_Intersection(
    extensions.ST_MakeValid(b.geom), extensions.ST_MakeEnvelope({west}, {south}, {east}, {north}, 4326)), 3)), 'hex') as wkb
from public.place_boundaries b
join public.places p on p.id = b.place_id
join vc on vc.boundary_id = b.id
where b.is_current and b.stats_eligibility = 'eligible' and vc.measured_value <= {cap}
  and b.bbox_west < {east} and b.bbox_east > {west} and b.bbox_south < {north} and b.bbox_north > {south}
order by p.place_type_id, p.name
"""


def query(sql: str) -> list[dict]:
    """Read-only selects through the Supabase CLI of the app checkout."""
    if not sql.lstrip().lower().startswith(("select", "with")):
        raise ValueError("only selects")
    run = subprocess.run(
        ["supabase", "db", "query", "--linked", "--output-format", "json", sql],
        cwd=APP, check=True, text=True, capture_output=True,
    )
    payload = json.loads(run.stdout)
    return payload["rows"] if isinstance(payload, dict) else payload


def command_places() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    rows = query(STORED_SQL)
    (DATA / "sa-stored.json").write_text(json.dumps(rows))
    print(f"sa-stored.json: {len(rows)} places")
    for w in WINDOWS:
        rows = query(WINDOW_SQL.format(west=w.west, south=w.south, east=w.east, north=w.north, cap=VERTEX_CAP))
        (DATA / f"{w.name}-places.json").write_text(json.dumps(rows))
        print(f"{w.name}-places.json: {len(rows)} boundaries")


def shape_of(row: dict):
    return polygonal(shapely.from_wkb(bytes.fromhex(row["wkb"])))


def snap_out(bounds, step: float = 0.1):
    """Out to a step every cell size divides."""
    west, south, east, north = bounds
    return (
        math.floor(west / step) * step, math.floor(south / step) * step,
        math.ceil(east / step) * step, math.ceil(north / step) * step,
    )


def sa_bounds(rows) -> tuple:
    shapes = [shape_of(row) for row in rows]
    west = min(s.bounds[0] for s in shapes)
    south = min(s.bounds[1] for s in shapes)
    east = max(s.bounds[2] for s in shapes)
    north = max(s.bounds[3] for s in shapes)
    return tuple(round(v, 2) for v in snap_out((west, south, east, north)))


# ---- fetch ------------------------------------------------------------------------


def input_file(window: str, column: Column, name: str) -> Path:
    return DATA / window / f"{column.id}--{name}.tif"


def snapshot_path() -> tuple[Path, str]:
    recipe = load("cropland-2024-v4")
    item = recipe["corrections"]
    dest = DATA / "corrections.geojson"
    if not dest.exists():
        subprocess.run(["gcloud", "storage", "cp", item["path"], str(dest)], check=True, capture_output=True)
    return dest, item["sha256"]


def command_fetch() -> None:
    authorize()
    total = 0
    started = time.time()
    rows = json.loads((DATA / "sa-stored.json").read_text())
    bounds = sa_bounds(rows)
    column = crop_column(2024)
    total += fetch_window(column.sources["v"], bounds, input_file("south-africa", column, "v"))
    print(f"south-africa {bounds}: {total:,} bytes", flush=True)
    for w in WINDOWS:
        for column in all_columns():
            for name, source in column.sources.items():
                size = fetch_window(source, w.bounds, input_file(w.name, column, name))
                total += size
                print(f"{w.name} {column.id} {name}: {size:,} bytes", flush=True)
    snapshot_path()
    print(json.dumps({"bytes": total, "seconds": round(time.time() - started, 1)}))


# ---- the checks ---------------------------------------------------------------------


def reader_for(window: str, column: Column, fixes=None) -> Reader:
    return Reader(column, {name: input_file(window, column, name) for name in column.sources}, fixes)


def crop_fixes(year: int) -> list:
    path, sha = snapshot_path()
    return corrections.load(path, sha, year)


def command_cropland(sizes) -> None:
    rows = json.loads((DATA / "sa-stored.json").read_text())
    column = crop_column(2024)
    out = {}
    for label, fixes in (("raw", None), ("corrected", crop_fixes(2024))):
        reader = reader_for("south-africa", column, fixes)
        for cell_deg in sizes if label == "raw" else sizes[:1]:
            k = cell_pixels(cell_deg)
            t0 = time.time()
            tallied = tally(reader, k)
            t_tally = time.time() - t0
            results, t_cover, t_count, rims = [], 0.0, 0.0, []
            for row in rows:
                geom = shape_of(row)
                t0 = time.time()
                cov = cover(geom, k)
                t_cover += time.time() - t0
                t0 = time.time()
                sums, pixels = ledger_count(reader, tallied, cov)
                t_count += time.time() - t0
                rims.append(pixels)
                valid, crops = float(sums[0]), float(sums[1])
                results.append({
                    "place_id": row["place_id"], "name": row["name"], "area_km2": row["area_km2"],
                    "crops": crops, "valid": valid,
                    "stored_crops": row["crops_area"], "stored_valid": row["valid_coverage"] * row["area_km2"],
                    "interior": len(cov.interior), "rim": len(cov.rim),
                })
            key = f"{label}-{cell_deg}"
            out[key] = {
                "tally_seconds": round(t_tally, 1), "cover_seconds": round(t_cover, 1), "count_seconds": round(t_count, 1),
                "rim_pixels_median": int(np.median(rims)), "rim_pixels_max": int(max(rims)), "places": results,
            }
            if label == "raw":
                bad = [r for r in results if not (agrees(r["crops"], r["stored_crops"]) and agrees(r["valid"], r["stored_valid"]))]
                worst = max(results, key=lambda r: abs(r["crops"] - r["stored_crops"]))
                print(f"{key}: {len(results) - len(bad)}/{len(results)} agree; worst crops diff {worst['crops'] - worst['stored_crops']:.6g} km2 ({worst['name']}); "
                      f"tally {t_tally:.1f}s cover {t_cover:.1f}s count {t_count:.1f}s", flush=True)
            else:
                changed = [r for r in results if abs(r["crops"] - r["stored_crops"]) > TOLERANCE_KM2]
                print(f"{key}: {len(changed)} places change with corrections", flush=True)
    (DATA / "results").mkdir(exist_ok=True)
    (DATA / "results" / "cropland.json").write_text(json.dumps(out, indent=1))
    print(f"peak memory {peak_memory_bytes():,} bytes")


def command_windows(sizes, only: str | None = None) -> None:
    summary = {}
    for w in WINDOWS:
        if only and w.name != only:
            continue
        rows = json.loads((DATA / f"{w.name}-places.json").read_text())
        places = [(row, shape_of(row)) for row in rows]
        places = [(row, geom) for row, geom in places if geom is not None]
        columns = all_columns()
        readers = {}
        for column in columns:
            fixes = crop_fixes(int(column.id.split("-")[1])) if column.id.startswith("cropland-") else None
            readers[column.id] = reader_for(w.name, column, fixes)
        # The direct count once per place and column, independent of the cell size.
        t0 = time.time()
        direct = {row["boundary_id"]: {c.id: direct_count(readers[c.id], geom, w.bounds) for c in columns} for row, geom in places}
        t_direct = time.time() - t0
        win = {"places": len(places), "direct_seconds": round(t_direct, 1), "sizes": {}}
        for cell_deg in sizes:
            k = cell_pixels(cell_deg)
            t0 = time.time()
            tallies = {c.id: tally(readers[c.id], k) for c in columns}
            t_tally = time.time() - t0
            # The figures as they come back from a float32 COG.
            stored32 = {cid: v.astype(np.float32).astype(np.float64) for cid, (v, _r, _c) in tallies.items()}
            tally_bytes = {}
            for c in columns:
                values, cr0, cc0 = tallies[c.id]
                names = [n for n, _ in c.bands]
                for dtype in ("float32", "float64"):
                    dest = DATA / "tallies" / f"{cell_deg}" / w.name / f"{c.id}-{dtype}.tif"
                    tally_bytes.setdefault(dtype, {})[c.id] = write_tally(values, cr0, cc0, k, names, dest, dtype)
            t0 = time.time()
            covers = {row["boundary_id"]: cover(geom, k, w.bounds) for row, geom in places}
            t_cover = time.time() - t0
            cover_bytes = sum(
                write_cover(DATA / "covers" / f"{cell_deg}" / w.name / f"{bid}.parquet", bid, 0, cov) for bid, cov in covers.items()
            )
            index = reverse_index(covers)
            t0 = time.time()
            checks, rims, worst = [], [], (0.0, None)
            float32_ok = True
            for row, _geom in places:
                bid = row["boundary_id"]
                cov = covers[bid]
                for c in columns:
                    values, cr0, cc0 = tallies[c.id]
                    rim, _pixels = rim_pass(readers[c.id], cov)
                    sums = interior_sum(values, cr0, cc0, cov) + rim
                    sums32 = interior_sum(stored32[c.id], cr0, cc0, cov) + rim
                    for i, (band, _fn) in enumerate(c.bands):
                        d = float(direct[bid][c.id][i])
                        ok = agrees(float(sums[i]), d)
                        float32_ok &= agrees(float(sums32[i]), d)
                        diff = abs(float(sums[i]) - d)
                        if diff > worst[0]:
                            worst = (diff, f"{row['name']} {c.id} {band}")
                        if not ok:
                            checks.append({"place": row["name"], "column": c.id, "band": band, "ledger": float(sums[i]), "direct": d})
                rims.append(len(cov.rim) * k * k)
            t_count = time.time() - t0
            win["sizes"][str(cell_deg)] = {
                "tally_seconds": round(t_tally, 1), "cover_seconds": round(t_cover, 1), "count_seconds": round(t_count, 1),
                "tally_bytes": {dtype: sum(v.values()) for dtype, v in tally_bytes.items()},
                "tally_bytes_by_column": tally_bytes,
                "cover_bytes": cover_bytes, "index_cells": len(index),
                "interior_cells": int(sum(len(c.interior) for c in covers.values())),
                "rim_cells": int(sum(len(c.rim) for c in covers.values())),
                "rim_pixels_median": int(np.median(rims)) if rims else 0, "rim_pixels_max": int(max(rims)) if rims else 0,
                "failures": checks, "worst_km2": worst[0], "worst": worst[1], "float32_ok": bool(float32_ok),
            }
            print(f"{w.name} {cell_deg}: {len(places)} places, {len(checks)} failures, worst {worst[0]:.3g} km2 ({worst[1]}), "
                  f"float32 ok {float32_ok}; tally {t_tally:.1f}s cover {t_cover:.1f}s count {t_count:.1f}s", flush=True)
        win["land_km2"] = float(tally(readers[crop_column(2024).id], cell_pixels(0.05))[0][0].sum())
        win["window_km2"] = float(row_areas(pixel_row(w.north), pixel_row(w.south) - pixel_row(w.north)).sum() * to_px(w.east - w.west))
        win["boundaries"] = [{"name": row["name"], "type": row["place_type_id"], "vertices": row["vertices"]} for row, _ in places]
        summary[w.name] = win
    (DATA / "results").mkdir(parents=True, exist_ok=True)
    name = f"windows-{only}.json" if only else "windows.json"
    (DATA / "results" / name).write_text(json.dumps(summary, indent=1))
    print(f"peak memory {peak_memory_bytes():,} bytes")


def peak_memory_bytes() -> int:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("places", "fetch", "cropland", "windows"))
    parser.add_argument("--sizes", default=",".join(str(s) for s in CELL_SIZES), help="cell sizes in degrees")
    parser.add_argument("--window", help="only this window")
    args = parser.parse_args()
    sizes = tuple(float(s) for s in args.sizes.split(","))
    if args.command == "places":
        command_places()
    elif args.command == "fetch":
        command_fetch()
    elif args.command == "cropland":
        command_cropland(sizes)
    else:
        command_windows(sizes, args.window)


if __name__ == "__main__":
    main()
