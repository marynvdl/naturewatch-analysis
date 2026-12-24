#!/usr/bin/env python3
"""The first ledger run (Stats Ledger task 05): covers, counts and the load into place_stats.

A run selects the current, eligible boundaries of published places under the vertex cap, cuts them into groups in
10 degree block order, and counts every ledger column for each boundary on Batch: the cells wholly inside from the
tally COGs of task 04, and the rim cells at full resolution with each rim pixel's coverage worked out once for all 21
columns. Each group writes its covers (under covers/0.01/v1/), the reverse index by block, its counts and a record. A
boundary that fails is an issue, not a failed group. `load` writes one stat_runs row a column, every band as a
place_stats row in km2, the issues and the selections, in one transaction.

  python stats/run.py select [--pilot]           boundaries, read-only, through the app's Supabase CLI
  python stats/run.py submit [--pilot] [--approved]
  python stats/run.py submit --check [--pilot] [--approved]   direct full-resolution counts of chosen places
  python stats/run.py records [--pilot]          totals of the group records written so far
  python stats/run.py pilotcheck                 the pilot against task 03 and the direct counts
  python stats/run.py check                      the full run against the direct counts
  python stats/run.py collect                    covers.json, the list of covered boundaries
  python stats/run.py submit --load [--approved] the rows into the hosted database, on Batch

With --columns pressure, each command works on the dominant-pressure run of task 07 instead: the 11 pressure-<year>-v1
columns, run pressure-001. It keeps only the non-zero rows (a counted place with no row has 0 km2 of that class),
and writes no covers: the task 05 run wrote them.

With --sweep (Central African Units task 03), each command works on a sweep instead, run <columns>-002: the boundaries
the first run would select that covers.json does not hold yet. The pressure sweep counts the ledger sweep's boundaries.
Its pilot takes the sweep's Nord-Ubangi units. collect --sweep adds the sweep's boundaries to covers.json, and a sweep's
load leaves the selections as they are.

The database URL is read on Batch from secret naturewatch-facts-database-url. It is never printed or stored.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def _tallies():
    spec = importlib.util.spec_from_file_location("tallies", HERE / "tallies.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["tallies"] = module
    spec.loader.exec_module(module)
    return module


tallies = _tallies()
ledger = tallies.ledger
batch = tallies.batch
gcs = tallies.gcs
gdal = tallies.gdal

CELL_DEG = tallies.CELL_DEG
K = tallies.K
METHOD_ID = "area-weighted-ledger-v1"
VERTEX_CAP = ledger.VERTEX_CAP
COVERS = f"gs://nature-watch-bucket/covers/{CELL_DEG}/v1/"
SCRATCH = "gs://nature-watch-bucket/scratch/ledger-run/"
WORK = ROOT / "data" / "ledger-run"
SECRET = ledger.cropland.SECRET
BLOCK_PX = ledger.to_px(tallies.BLOCK_DEG)
BLOCK_CELLS = tallies.BLOCK_CELLS
PIECE_CELLS = round(ledger.PIECE_DEG / CELL_DEG)
SUB_CELLS = 10  # a rim window is at most 10 x 10 cells (0.1 degree): it reads only the sprout tiles near the edge
TASKS = 64
PARALLEL = 8  # one external address a machine, and europe-west1 allows 8
SHAPE = {**batch.SHAPE, "machine": "n2-standard-2", "disk_gb": 30}
# A rerun of groups that ran out of memory on 8 GB. Same count, twice the memory.
RERUN_SHAPE = {**SHAPE, "machine": "n2-highmem-2", "memory_mib": "15000"}
# Task 05's large ecoregion rims needed 16 GB; the pressure count starts there. A group is about 10 minutes, so an
# hour and one retry bound a runaway.
PRESSURE_SHAPE = {**RERUN_SHAPE, "max_run_seconds": 3600, "max_retries": 1}
# A sweep holds ecoregions too, whose rims needed 16 GB in task 05; its task is about twice the pilot-scaled time.
SWEEP_SHAPE = {**RERUN_SHAPE, "max_run_seconds": 1800, "max_retries": 1}
PYARROW = "pyarrow==15.0.2"  # the image's numpy is 1.26; later pyarrow wheels need numpy 2
SHAPES_AT_ONCE = 100
# Hansen's GeoTIFFs are strips one row high and 10 degrees wide, so any window reads whole rows. Its reads go through
# 1 degree bands of whole rows, kept in memory, and the strips stay out of GDAL's cache.
STRIPED_THEMES = {"hansen-gfc"}
STRIP_ROWS = ledger.to_px(1)
STRIP_BANDS_KEPT = 3  # about 1 GB
COLUMN_THREADS = 8  # the columns of a place read at once; each read mostly waits on the bucket
GDAL_CACHE = int(2.5 * 2**30)  # the source tiles of a task's nearby places, with room for one Hansen band
CODE_FILES = ("stats/run.py", *tallies.CODE_FILES, "cookbook/recipes/pressure-2015-2025-v1.yaml")
CROP_PERIOD = date(2024, 1, 1)  # the year place_crops_percent reads
PRESSURE = ledger.load(ledger.PRESSURE_RECIPE)
PRESSURE_YEARS = range(PRESSURE["years"]["first"], PRESSURE["years"]["last"] + 1)
COLUMN_SETS = {
    "ledger": ledger.all_columns,
    "pressure": lambda: [ledger.pressure_column(y) for y in PRESSURE_YEARS],
}
# The pressure sprout keeps its 11 years in one pixel-interleaved tile. A count reads each rim window once for all
# years (YearsReader), one file handle a thread; the /vsicurl/ cache lets the threads share a downloaded tile.
PRESSURE_CURL_CACHE = 256 * 2**20
PRESSURE_GDAL_CACHE = 2**30
PRESSURE_NODATA = int(PRESSURE["nodata"])
PRESSURE_CLASSES = sorted(int(code) for code in PRESSURE["classes"])
PRESSURE_LUT = np.full(256, len(PRESSURE_CLASSES), dtype=np.int64)  # code -> band index; others to a dropped bin
PRESSURE_LUT[PRESSURE_CLASSES] = np.arange(len(PRESSURE_CLASSES))
KIND = "ledger"  # the laptop's column set, from --columns; a Batch task reads its plan's
SWEEP = False  # from --sweep: run <columns>-002, the boundaries covers.json does not hold yet
SWEEP_PILOT_SOURCE = "ssd-nuf-nord-ubangi"  # the six Nord-Ubangi units
SWEEP_GROUP_WEIGHT = 300  # boundary_weight a sweep task; task 05 groups were about 1,470


# --------------------------------------------------------------------------
# Pure helpers: no network. These are what the tests cover.
# --------------------------------------------------------------------------


def theme_of(column_id: str) -> str:
    """roads-2026-10-v1 -> roads, cropland-2015-v2 -> cropland, hansen-gfc-2025-v1 -> hansen-gfc."""
    return re.sub(r"-\d{4}(-\d{2})?-v\d+$", "", column_id)


def columns_of(plan: dict) -> list:
    return COLUMN_SETS[plan.get("columns", "ledger")]()


def stat_of(column_id: str, band: str) -> tuple[str, int | None]:
    """The stat id of a ledger band, and its year when the band has one (cropland, tree loss and pressure)."""
    theme = theme_of(column_id)
    if theme == "pressure":
        return f"dominant_{band}_area", int(column_id.split("-")[1])
    if theme == "cropland":
        year = int(column_id.split("-")[1])
        return {"valid": "crops_valid_area", "crops": "crops_area"}[band], year
    if theme == "buildings":
        return {"valid": "built_valid_area", "built": "built_area"}[band], None
    if theme == "hansen-gfc":
        return "tree_loss_area", int(band.removeprefix("loss_"))
    name = theme.replace("-", "_")
    if band == "any":
        return f"{name}_area", None
    kind = band.partition("_")[2].replace("-", "_")
    return f"{name}_{kind}_area", None


def period_of(year: int | None, sprout_period: tuple[date, date]) -> tuple[date, date]:
    if year is None:
        return sprout_period
    return date(year, 1, 1), date(year, 12, 31)


def stat_ids(columns) -> list[str]:
    return sorted({stat_of(c.id, name)[0] for c in columns for name, _fn in c.bands})


def block_of_pixel(row: int, col: int) -> str:
    return batch.block_name(-180 + (col // BLOCK_PX) * tallies.BLOCK_DEG, 90 - (row // BLOCK_PX + 1) * tallies.BLOCK_DEG)


def col_of_block(block: str) -> int:
    """The first global pixel column of a 10 degree block."""
    west, _south, _east, _north = tallies.block_bounds(block)
    return ledger.pixel_col(west)


def block_of_cell(row: int, col: int) -> str:
    return batch.block_name(-180 + (col // BLOCK_CELLS) * tallies.BLOCK_DEG, 90 - (row // BLOCK_CELLS + 1) * tallies.BLOCK_DEG)


def boundary_weight(b: dict) -> float:
    """Rough work of one boundary: its rim follows the vertices, its interior reads one tally window a degree."""
    return 0.05 + float(b["vertices"]) / 2000 + float(b["area_km2"]) / 10000


def centre_block(b: dict) -> str:
    lon = (float(b["bbox_west"]) + float(b["bbox_east"])) / 2
    lat = (float(b["bbox_south"]) + float(b["bbox_north"])) / 2
    return batch.block_name(int(np.floor(lon / 10)) * 10, int(np.floor(lat / 10)) * 10)


def plan_groups(boundaries: list[dict], count: int) -> list[list[str]]:
    """Boundaries in 10 degree block order, then north to south by degree, cut into runs of similar weight.

    North to south lets a task read each 1 degree band of Hansen's strips once."""
    order = sorted(boundaries, key=lambda b: (centre_block(b), -np.floor(float(b["bbox_north"])),
                                              -boundary_weight(b), b["boundary_id"]))
    weights = {b["boundary_id"]: boundary_weight(b) for b in boundaries}
    return batch.groups([b["boundary_id"] for b in order], weights, min(count, len(order)))


def group_name(index: int) -> str:
    return f"g{index:04d}"


def sweep_rows(rows: list[dict], covered: set[str], pilot: bool) -> list[dict]:
    """The selected boundaries covers.json does not hold; for the pilot, only those of the pilot's source."""
    out = [r for r in rows if r["boundary_id"] not in covered]
    if pilot:
        out = [r for r in out if r.get("source_id") == SWEEP_PILOT_SOURCE]
    return out


def sweep_tasks(rows: list[dict]) -> int:
    """One task for every SWEEP_GROUP_WEIGHT of work, at least one and at most PARALLEL."""
    weight = sum(boundary_weight(r) for r in rows)
    return max(1, min(PARALLEL, int(np.ceil(weight / SWEEP_GROUP_WEIGHT))))


def merged_covers(body: dict, files: dict) -> dict:
    """covers.json with a sweep's boundaries added. A boundary already covered keeps its entry."""
    added = {bid: entry for bid, entry in files.items() if bid not in body["boundaries"]}
    return {**body, "boundaries": {**body["boundaries"], **added},
            "sweeps": [*body.get("sweeps", []), {"files": len(added)}]}


@dataclass
class RimWindow:
    row0: int  # global pixel row
    col0: int
    rows: int
    cols: int
    r: np.ndarray  # pixel rows within the window that a rim part covers
    c: np.ndarray
    weight: np.ndarray  # coverage x pixel km2


def coverage(shapes, row0: int, col0: int, rows: int, cols: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """exactextract's pixel coverage of the shapes over one window, as ledger.weighted_sums works it out."""
    west = ledger.ORIGIN_X + col0 * ledger.PIXEL
    north = ledger.ORIGIN_Y - row0 * ledger.PIXEL
    dummy = ledger.NumPyRasterSource(np.zeros((rows, cols), dtype=np.uint8), west, north - rows * ledger.PIXEL,
                                     west + cols * ledger.PIXEL, north)
    features = ledger.JSONFeatureSource([{"type": "Feature", "properties": {}, "geometry": ledger.mapping(s)} for s in shapes])
    ids, parts = [], []
    for feature in ledger.exact_extract(dummy, features, ["cell_id", "coverage"]):
        ids.append(np.asarray(feature["properties"]["cell_id"], dtype=np.int64))
        parts.append(np.asarray(feature["properties"]["coverage"], dtype=np.float64))
    ids = np.concatenate(ids) if ids else np.zeros(0, np.int64)
    cover = np.concatenate(parts) if parts else np.zeros(0)
    r, c = np.divmod(ids, cols)
    return r, c, cover


def rim_windows(cov) -> list[RimWindow]:
    """The rim parts in windows of at most SUB_CELLS x SUB_CELLS cells, each with its pixel coverage, once."""
    k = cov.k
    groups: dict = {}
    for row, col, shape in cov.rim_parts:
        groups.setdefault((row // SUB_CELLS, col // SUB_CELLS), []).append((row, col, shape))
    out = []
    for items in groups.values():
        rows = [r for r, _, _ in items]
        cols = [c for _, c, _ in items]
        r0, r1, c0, c1 = min(rows), max(rows) + 1, min(cols), max(cols) + 1
        row0, col0, nrows, ncols = r0 * k, c0 * k, (r1 - r0) * k, (c1 - c0) * k
        r, c, cover = coverage([s for _, _, s in items], row0, col0, nrows, ncols)
        out.append(RimWindow(row0, col0, nrows, ncols, r, c, cover * ledger.row_areas(row0, nrows)[r]))
    return out


def column_rim(reader, windows: list[RimWindow]) -> np.ndarray:
    bands = reader.column.bands
    total = np.zeros(len(bands), dtype=np.float64)
    for w in windows:
        if not len(w.r):
            continue
        values = reader.read(w.row0, w.col0, w.rows, w.cols)
        picked = {name: array[w.r, w.c] for name, array in values.items()}
        for i, (_name, fn) in enumerate(bands):
            total[i] += float(np.sum(w.weight * np.asarray(fn(picked), dtype=np.float64)))
    return total


def interior_pieces(cov) -> list[tuple[int, int, int, int, np.ndarray, np.ndarray]]:
    """The interior cells grouped by 1 degree piece: (cell row0, col0, rows, cols, rows within, cols within)."""
    if not len(cov.interior):
        return []
    keys = (cov.interior[:, 0] // PIECE_CELLS) * 1_000_000 + cov.interior[:, 1] // PIECE_CELLS
    out = []
    for key in np.unique(keys):
        cells = cov.interior[keys == key]
        r0, c0 = int(cells[:, 0].min()), int(cells[:, 1].min())
        rows, cols = int(cells[:, 0].max()) - r0 + 1, int(cells[:, 1].max()) - c0 + 1
        out.append((r0, c0, rows, cols, cells[:, 0] - r0, cells[:, 1] - c0))
    return out


def column_interior(read_cells, nbands: int, pieces) -> np.ndarray:
    """read_cells(cell row0, cell col0, rows, cols) -> (bands, rows, cols) of the tally."""
    total = np.zeros(nbands, dtype=np.float64)
    for r0, c0, rows, cols, r, c in pieces:
        values = np.asarray(read_cells(r0, c0, rows, cols), dtype=np.float64).reshape(nbands, rows, cols)
        total += values[:, r, c].sum(axis=1)
    return total


class BlockReader:
    """A column's inputs through block-sized VRTs, opened once a block. A window must lie inside one 10 degree block."""

    def __init__(self, column, work: Path, fixes=None, input_vrt=None, strip_rows: int | None = None):
        self.column = column
        self.work = work
        self.fixes = fixes
        self.readers: dict = {}
        self.input_vrt = input_vrt or tallies.input_vrt
        self.strip_rows = strip_rows or (STRIP_ROWS if theme_of(column.id) in STRIPED_THEMES else None)
        self.bands: dict = {}  # (block, first row) -> {source name: rows x block width}, oldest first
        self.files: dict = {}  # block -> {source name: block VRT}, or None where Hansen has no tile

    def files_of(self, block: str) -> dict | None:
        if block not in self.files:
            bounds = tallies.block_bounds(block)
            files = {}
            for name, source in self.column.sources.items():
                files[name] = self.input_vrt(source, bounds, self.work / f"{self.column.id}--{name}--{block}.vrt")
            self.files[block] = None if any(p is None for p in files.values()) else files
        return self.files[block]

    def reader(self, block: str):
        if block not in self.readers:
            files = self.files_of(block)
            self.readers[block] = None if files is None else ledger.Reader(self.column, files, self.fixes)
        return self.readers[block]

    def read(self, row0: int, col0: int, rows: int, cols: int) -> dict:
        block = block_of_pixel(row0, col0)
        if block_of_pixel(row0 + rows - 1, col0 + cols - 1) != block:
            raise ValueError("a read crosses a 10 degree block")
        if self.files_of(block) is None:  # Hansen without a lossyear tile here: no loss
            return {name: np.zeros((rows, cols), dtype=np.uint8) for name in self.column.sources}
        if self.strip_rows is None:
            return self.reader(block).read(row0, col0, rows, cols)
        return self.read_strips(block, row0, col0, rows, cols)

    def band(self, block: str, top: int) -> dict:
        key = (block, top)
        if key not in self.bands:
            reader = self.reader(block)
            block_row0 = (top // BLOCK_PX) * BLOCK_PX
            rows = min(self.strip_rows, block_row0 + BLOCK_PX - top)
            self.bands[key] = reader.read(top, col_of_block(block), rows, BLOCK_PX)
            # Closing the files frees their strips from GDAL's cache, which then keeps the other columns' tiles.
            # The block reopens for its next band.
            del self.readers[block]
            while len(self.bands) > STRIP_BANDS_KEPT:
                del self.bands[next(iter(self.bands))]
        return self.bands[key]

    def read_strips(self, block: str, row0: int, col0: int, rows: int, cols: int) -> dict:
        c = col0 - col_of_block(block)
        parts: dict = {name: [] for name in self.column.sources}
        row = row0
        while row < row0 + rows:
            top = row - (row - (row // BLOCK_PX) * BLOCK_PX) % self.strip_rows
            band = self.band(block, top)
            end = min(row0 + rows, top + len(next(iter(band.values()))))
            for name, values in band.items():
                parts[name].append(values[row - top:end - top, c:c + cols])
            row = end
        return {name: np.concatenate(p) if len(p) > 1 else p[0] for name, p in parts.items()}


SECONDS: dict = {}  # seconds a task spent on the covers and on each column, summed over threads
_SECONDS_LOCK = threading.Lock()


def add_seconds(part: str, seconds: float) -> None:
    with _SECONDS_LOCK:
        SECONDS[part] = SECONDS.get(part, 0.0) + seconds


class YearsReader:
    """Every year of the pressure sprout through one block VRT a block, so one read serves the 11 columns.

    Each thread opens its own handle: a GDAL dataset is not safe to read from two threads at once."""

    def __init__(self, work: Path):
        self.work = work
        self.local = threading.local()
        self.lock = threading.Lock()
        self.files: dict = {}

    def file_of(self, block: str) -> str:
        with self.lock:
            if block not in self.files:
                dest = self.work / f"pressure-years--{block}.vrt"
                gdal.BuildVRT(str(dest), [ledger.vsi(ledger.vrt_of(PRESSURE))], outputBounds=tallies.block_bounds(block),
                              xRes=ledger.PIXEL, yRes=ledger.PIXEL, srcNodata=PRESSURE_NODATA, VRTNodata=PRESSURE_NODATA)
                self.files[block] = str(dest)
            return self.files[block]

    def read(self, row0: int, col0: int, rows: int, cols: int) -> np.ndarray:
        """(years, rows, cols) of class codes."""
        block = block_of_pixel(row0, col0)
        if block_of_pixel(row0 + rows - 1, col0 + cols - 1) != block:
            raise ValueError("a read crosses a 10 degree block")
        handles = self.local.__dict__.setdefault("handles", {})
        if block not in handles:
            handles.clear()  # a thread keeps one block open
            handles[block] = gdal.Open(self.file_of(block))
        ds = handles[block]
        west, _south, _east, north = tallies.block_bounds(block)
        return ds.ReadAsArray(col0 - ledger.pixel_col(west), row0 - ledger.pixel_row(north), cols, rows)


def years_rim(reader: YearsReader, windows: list[RimWindow], pool=None) -> np.ndarray:
    """(years, classes) km2 of the rim: each window read once, every year's classes summed by weight."""
    years, nclass = len(PRESSURE_YEARS), len(PRESSURE_CLASSES)

    def one(w: RimWindow) -> np.ndarray:
        out = np.zeros((years, nclass), dtype=np.float64)
        if not len(w.r):
            return out
        values = reader.read(w.row0, w.col0, w.rows, w.cols)[:, w.r, w.c]
        for i in range(years):
            out[i] = np.bincount(PRESSURE_LUT[values[i]], weights=w.weight, minlength=nclass + 1)[:nclass]
        return out

    parts = pool.map(one, windows) if pool is not None else map(one, windows)
    return sum(parts, np.zeros((years, nclass), dtype=np.float64))


def count_boundary(shape, columns, readers: dict, cell_readers: dict, pool=None):
    """Every band of every column for one shape. Returns the cover and {column id: sums}.

    With a thread pool the columns read at once: each has its own files, and a read mostly waits on the bucket."""
    t0 = time.perf_counter()
    cov = ledger.cover(shape, K)
    windows = rim_windows(cov)
    pieces = interior_pieces(cov)
    add_seconds("covers", time.perf_counter() - t0)
    if "years" in readers:  # the pressure columns: one read of each rim window for every year
        t = time.perf_counter()
        rim = years_rim(readers["years"], windows, pool)
        add_seconds("rim", time.perf_counter() - t)
        t = time.perf_counter()
        inner = dict((pool.map if pool is not None else map)(
            lambda c: (c.id, column_interior(cell_readers[c.id], len(c.bands), pieces)), columns))
        add_seconds("interior", time.perf_counter() - t)
        return cov, {c.id: inner[c.id] + rim[i] for i, c in enumerate(columns)}

    def one(column):
        t = time.perf_counter()
        nb = len(column.bands)
        sums = column_interior(cell_readers[column.id], nb, pieces) + column_rim(readers[column.id], windows)
        add_seconds(column.id, time.perf_counter() - t)
        return column.id, sums

    return cov, dict(pool.map(one, columns) if pool is not None else map(one, columns))


def count_group(shapes, ids: list[str], columns, readers: dict, cells: dict):
    """Count each (boundary id, shape). A boundary that fails, has no polygon or is missing is an issue."""
    counted, covers, issues = {}, {}, []
    seen = set()
    with ThreadPoolExecutor(COLUMN_THREADS) as pool:
        _count_shapes(shapes, columns, readers, cells, pool, counted, covers, issues, seen)
    for bid in ids:
        if bid not in seen:
            issues.append({"boundary_id": bid, "outcome": "skipped", "reason": "boundary not found"})
    rim_px = sum(len(cov.rim) for cov in covers.values()) * K * K
    return counted, covers, issues, rim_px


def _count_shapes(shapes, columns, readers, cells, pool, counted, covers, issues, seen) -> None:
    for bid, shape in shapes:
        seen.add(bid)
        if shape is None:
            issues.append({"boundary_id": bid, "outcome": "skipped", "reason": "no polygon in the boundary"})
            continue
        t0 = time.perf_counter()
        try:
            cov, sums = count_boundary(shape, columns, readers, cells, pool)
        except Exception as error:  # One boundary must not stop the group.
            issues.append({"boundary_id": bid, "outcome": "failed", "reason": f"{type(error).__name__}: {error}"[:500]})
            print(f"{bid}: failed: {type(error).__name__}: {error}", flush=True)
            continue
        cov.rim_parts = []  # the covers keep only the cells; an ecoregion's rim shapes are large
        counted[bid], covers[bid] = sums, cov
        seconds = time.perf_counter() - t0
        if seconds > 60:
            print(f"{bid}: {seconds:.0f}s, {len(cov.interior)} interior and {len(cov.rim)} rim cells", flush=True)


def place_stat_rows(column, sums, sprout_period: tuple[date, date]) -> list[tuple[str, date, date, float]]:
    """(stat id, period start, period end, value) for each band of a column: zeros kept, nothing derived."""
    out = []
    for (name, _fn), value in zip(column.bands, sums):
        stat, year = stat_of(column.id, name)
        start, end = period_of(year, sprout_period)
        out.append((stat, start, end, float(value)))
    return out


def selection_of(boundaries: list[dict], cap: int, finding: str, pilot: bool) -> dict:
    by_type: dict = {}
    for b in boundaries:
        by_type[b["place_type_id"]] = by_type.get(b["place_type_id"], 0) + 1
    return {
        "boundaries": "current",
        "stats_eligibility": "eligible",
        "publication_status": "published",
        "vertex_cap": cap,
        "vertex_finding": finding,
        "count": len(boundaries),
        "by_place_type": dict(sorted(by_type.items())),
        "pilot": "the 941 South Africa places of the 22 October 2026 run" if pilot else None,
    }


def run_selection(selection: dict, column, snapshot: dict | None) -> dict:
    """The stat_runs.selection of one column's run."""
    return {
        **{k: v for k, v in selection.items() if v is not None},
        "cell_deg": CELL_DEG,
        "tally": tallies.column_prefix(column.id, False),
        "covers": COVERS,
        "corrections": snapshot,
    }


# --------------------------------------------------------------------------
# Batch tasks
# --------------------------------------------------------------------------


def run_prefix(plan: dict) -> str:
    return f"{SCRATCH}{plan['run']}/"


def covers_prefix(plan: dict) -> str:
    return f"{run_prefix(plan)}covers/" if plan["pilot"] else COVERS


SHAPES_SQL = """
select id::text as boundary_id, extensions.ST_AsBinary(geom) as wkb
from public.place_boundaries
where id = any(%s::uuid[])
"""


def database_url() -> str:
    return os.environ.get("DATABASE_URL") or ledger.cropland.fetch_database_url()


def fetch_shapes(url: str, ids: list[str]):
    with ledger.cropland.connect(url) as conn:
        for start in range(0, len(ids), SHAPES_AT_ONCE):
            rows = conn.execute(SHAPES_SQL, (ids[start:start + SHAPES_AT_ONCE],)).fetchall()
            for row in rows:
                yield row["boundary_id"], ledger.polygonal(ledger.shapely.from_wkb(bytes(row["wkb"])))


def open_cells(column):
    path = gcs.gs_to_vsi(gcs.gs_join(tallies.column_prefix(column.id, False), f"{column.id}.vrt"))
    ds = gdal.Open(path)

    def read(r0, c0, rows, cols):
        return ds.ReadAsArray(c0, r0, cols, rows)

    return read


def write_parquet(table, dest: str, work: Path) -> int:
    import pyarrow.parquet as pq

    local = work / dest.rsplit("/", 1)[-1]
    with open(local, "wb") as handle:
        pq.write_table(table, handle, compression="zstd")
    size = local.stat().st_size
    tallies.upload(local, dest)
    local.unlink()
    return size


def write_group(plan: dict, name: str, boundaries: dict, counted: dict, covers: dict, work: Path) -> dict:
    import pyarrow as pa

    pressure = plan.get("columns") == "pressure"
    ids, columns, bands, values = [], [], [], []
    for bid, sums in counted.items():
        for column in columns_of(plan):
            for (band, _fn), value in zip(column.bands, sums[column.id]):
                if pressure and value == 0:
                    continue
                ids.append(bid)
                columns.append(column.id)
                bands.append(band)
                values.append(float(value))
    counts = pa.table({"boundary_id": ids, "column": columns, "band": bands, "value": pa.array(values, pa.float64())})
    sizes = {"counts": write_parquet(counts, f"{run_prefix(plan)}counts/{name}.parquet", work), "rows": counts.num_rows}
    if pressure:
        sizes["covers"] = sizes["index"] = 0
        return sizes

    rows = {"boundary_id": [], "version": [], "cell_row": [], "cell_col": [], "rim": []}
    for bid, cov in covers.items():
        cells = np.concatenate([cov.interior, cov.rim]) if len(cov.interior) + len(cov.rim) else np.zeros((0, 2), np.int64)
        n = len(cells)
        rows["boundary_id"] += [bid] * n
        rows["version"] += [int(boundaries[bid]["version"])] * n
        rows["cell_row"] += cells[:, 0].astype(int).tolist()
        rows["cell_col"] += cells[:, 1].astype(int).tolist()
        rows["rim"] += [False] * len(cov.interior) + [True] * len(cov.rim)
    table = pa.table({"boundary_id": rows["boundary_id"], "version": pa.array(rows["version"], pa.int32()),
                      "cell_row": pa.array(rows["cell_row"], pa.int32()), "cell_col": pa.array(rows["cell_col"], pa.int32()),
                      "rim": pa.array(rows["rim"], pa.bool_())})
    prefix = covers_prefix(plan)
    sizes["covers"] = write_parquet(table, f"{prefix}boundaries/{plan['run']}-{name}.parquet", work)
    # The reverse index: the same cells by 10 degree block, so a changed cell finds its boundaries in one folder.
    sizes["index"] = 0
    if table.num_rows:
        keys = (np.asarray(rows["cell_row"]) // BLOCK_CELLS) * 1000 + np.asarray(rows["cell_col"]) // BLOCK_CELLS
        index = table.select(["cell_row", "cell_col", "boundary_id", "version"])
        for key in np.unique(keys):
            block = block_of_cell(int(key // 1000) * BLOCK_CELLS, int(key % 1000) * BLOCK_CELLS)
            part = index.filter(pa.array(keys == key)).sort_by([("cell_row", "ascending"), ("cell_col", "ascending")])
            sizes["index"] += write_parquet(part, f"{prefix}index/{block}/{plan['run']}-{name}.parquet", work)
    return sizes


def run_count(plan: dict, work: Path) -> None:
    index = int(os.environ.get("BATCH_TASK_INDEX", "0"))
    name = plan["group_names"][index] if "group_names" in plan else group_name(index)
    record_path = f"{run_prefix(plan)}groups/{name}.json"
    if batch.read_record(record_path) is not None:
        print(f"skip {name}: already written", flush=True)
        return
    started = time.perf_counter()
    ids = plan["groups"][index]
    boundaries = {bid: plan["boundaries"][bid] for bid in ids}
    columns = columns_of(plan)
    if plan.get("columns") == "pressure":
        readers = {"years": YearsReader(work)}
    else:
        fixes = {c.id: tallies.fixes_of(c) for c in columns}
        readers = {c.id: BlockReader(c, work, fixes[c.id]) for c in columns}
    cells = {c.id: open_cells(c) for c in columns}
    counted, covers, issues, rim_px = count_group(fetch_shapes(database_url(), ids), ids, columns, readers, cells)
    sizes = write_group(plan, name, boundaries, counted, covers, work)
    record = {
        "group": name,
        "boundaries": len(ids),
        "counted": len(counted),
        "issues": issues,
        "rows": sizes.pop("rows"),
        "rim_pixels": rim_px,
        "bytes": sizes,
        "bytes_read": bytes_read(),
        "seconds": round(time.perf_counter() - started, 1),
        "peak_memory_bytes": batch.peak_memory_bytes(),
        "part_seconds": {k: round(v, 1) for k, v in sorted(SECONDS.items(), key=lambda kv: -kv[1])},
        "written": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    gcs.vsi_write_text(gcs.gs_to_vsi(record_path), json.dumps(record, indent=1) + "\n")
    print(json.dumps({k: v for k, v in record.items() if k != "issues"} | {"issues": len(issues)}), flush=True)


def run_check(plan: dict, work: Path) -> None:
    """Direct full-resolution counts of the check places, and the per-column rim pass of the ledger sample."""
    out_path = f"{run_prefix(plan)}check/{plan['check_name']}.json"
    columns = columns_of(plan)
    fixes = {c.id: tallies.fixes_of(c) for c in columns}
    readers = {c.id: BlockReader(c, work, fixes[c.id]) for c in columns}
    cells = {c.id: open_cells(c) for c in columns}
    ids = plan["check"]["direct"] + plan["check"]["rim_pass"]
    out = {}
    for bid, shape in fetch_shapes(database_url(), ids):
        t0 = time.perf_counter()
        entry = {}
        if bid in plan["check"]["direct"]:
            entry["direct"] = {c.id: ledger.direct_count(readers[c.id], shape).tolist() for c in columns}
        else:
            cov = ledger.cover(shape, K)
            pieces = interior_pieces(cov)
            entry["rim_pass"] = {}
            for c in columns:
                rim, _pixels = ledger.rim_pass(readers[c.id], cov)
                entry["rim_pass"][c.id] = (column_interior(cells[c.id], len(c.bands), pieces) + rim).tolist()
        entry["seconds"] = round(time.perf_counter() - t0, 1)
        out[bid] = entry
        print(f"{bid}: {entry['seconds']}s", flush=True)
    gcs.vsi_write_text(gcs.gs_to_vsi(out_path), json.dumps(out) + "\n")


REGISTERED_SQL = """
select
  (select coalesce(json_object_agg(id, json_build_array(period_start, period_end)), '{}'::json)
   from public.sprouts where id = any(%s)) as sprouts,
  (select coalesce(json_agg(id), '[]'::json) from public.stats where id = any(%s)) as stats,
  exists (select 1 from public.stat_methods where id = %s) as method
"""

INSERT_RUN = """
insert into public.stat_runs (
  sprout_id, stat_method_id, selection, boundary_count, code_version, batch_job_id, status, started_at
) values (%s, %s, %s::jsonb, %s, %s, %s, 'running', %s)
returning id::text as id
"""

COPY_STATS = """
copy public.place_stats (
  stat_run_id, sprout_id, stat_method_id, place_id, boundary_id, stat_id,
  period_start, period_end, value, calculated_at
) from stdin
"""

INSERT_ISSUE = """
insert into public.stat_run_issues (stat_run_id, boundary_id, outcome, reason) values (%s, %s, %s, %s)
"""

SELECT_SQL = """
insert into public.stat_selections (stat_id, period_start, sprout_id, stat_method_id, selected_at)
values (%s, %s, %s, %s, now())
on conflict (stat_id, period_start) do update
set sprout_id = excluded.sprout_id, stat_method_id = excluded.stat_method_id, selected_at = now()
"""

# The 22 October 2026 run stored a percent and a coverage. The ledger stores km2 only, and
# place_stats_preferred derives crops_percent, so those selections go.
UNSELECT_SQL = """
delete from public.stat_selections
where stat_id in ('crops_percent', 'valid_coverage') and period_start = %s
"""

FINISH_SQL = """
update public.stat_runs set status = %s, finished_at = now() where id = any(%s::uuid[]) and status = 'running'
"""


# The list reads a materialized copy, one row a place, of what each load changes: the
# 2024 cropland percent for the ledger, the Intact percent for the dominant pressure.
REFRESH_SQL = {
    "ledger": "select public.refresh_place_crops_percent()",
    "pressure": "select public.refresh_place_intact_percent()",
}


def refresh_sql(columns: str) -> str:
    return REFRESH_SQL[columns]


def read_counts(plan: dict, name: str, work: Path):
    local = work / f"counts-{name}.parquet"
    gcs.vsi_copy(gcs.gs_to_vsi(f"{run_prefix(plan)}counts/{name}.parquet"), str(local))
    table = read_parquet(local)
    local.unlink()
    return table


def run_load(plan: dict, work: Path) -> None:
    count_plan = plan["count_plan"]
    columns = columns_of(count_plan)
    names = [group_name(i) for i in range(len(count_plan["groups"]))]
    records = {}
    for name in names:
        record = batch.read_record(f"{run_prefix(count_plan)}groups/{name}.json")
        if record is None:
            raise SystemExit(f"group {name} has no record")
        records[name] = record
    issues = [i for r in records.values() for i in r["issues"]]
    if sum(r["counted"] for r in records.values()) + len(issues) != len(count_plan["boundaries"]):
        raise SystemExit("the counted boundaries and the issues do not add up to the selection")
    snapshots = {c.id: (s[0] if (s := tallies.snapshot_of(c)) else None) for c in columns}
    wanted = stat_ids(columns)
    url = database_url()
    with ledger.cropland.connect(url) as conn:
        found = conn.execute(REGISTERED_SQL, ([c.id for c in columns], wanted, METHOD_ID)).fetchone()
        missing = sorted({c.id for c in columns} - set(found["sprouts"])) + sorted(set(wanted) - set(found["stats"]))
        if missing or not found["method"]:
            raise SystemExit(f"not registered: {missing or METHOD_ID}")
        periods = {cid: (date.fromisoformat(a), date.fromisoformat(b)) for cid, (a, b) in found["sprouts"].items()}
        started = datetime.fromisoformat(count_plan["submitted"])
        t0 = time.perf_counter()
        with conn.transaction():
            conn.execute("set local statement_timeout = 0")
            runs = {}
            for column in columns:
                selection = run_selection(count_plan["selection"], column, snapshots[column.id])
                row = conn.execute(INSERT_RUN, (column.id, METHOD_ID, json.dumps(selection), len(count_plan["boundaries"]),
                                                count_plan["code"], count_plan["job"], started)).fetchone()
                runs[column.id] = row["id"]
            calculated = conn.execute("select now() as t").fetchone()["t"]
            by_column = {c.id: c for c in columns}
            written = 0
            with conn.cursor() as cur, cur.copy(COPY_STATS) as copy:
                for name in names:
                    table = read_counts(count_plan, name, work).to_pydict()
                    for bid, cid, band, value in zip(table["boundary_id"], table["column"], table["band"], table["value"]):
                        stat, year = stat_of(cid, band)
                        start, end = period_of(year, periods[cid])
                        copy.write_row((runs[cid], cid, METHOD_ID, count_plan["boundaries"][bid]["place_id"], bid,
                                        stat, start, end, value, calculated))
                        written += 1
                    print(f"{name}: {written:,} rows so far", flush=True)
            for issue in issues:
                for column in columns:
                    conn.execute(INSERT_ISSUE, (runs[column.id], issue["boundary_id"], issue["outcome"], issue["reason"]))
            if not count_plan.get("sweep"):  # a sweep counts with the selected sprouts and method
                for column in columns:
                    for name, _fn in column.bands:
                        stat, year = stat_of(column.id, name)
                        conn.execute(SELECT_SQL, (stat, period_of(year, periods[column.id])[0], column.id, METHOD_ID))
                if count_plan.get("columns", "ledger") == "ledger":
                    conn.execute(UNSELECT_SQL, (CROP_PERIOD,))
            conn.execute(FINISH_SQL, ("partial" if issues else "succeeded", list(runs.values())))
            conn.execute(refresh_sql(count_plan.get("columns", "ledger")))
        stored = conn.execute("select count(*) as n from public.place_stats where stat_run_id = any(%s::uuid[])",
                              (list(runs.values()),)).fetchone()["n"]
    print(json.dumps({"runs": runs, "rows": written, "stored": stored, "issues": len(issues),
                      "seconds": round(time.perf_counter() - t0, 1), "peak_memory_bytes": batch.peak_memory_bytes()}), flush=True)
    if stored != written:
        raise SystemExit(f"stored {stored} rows, wrote {written}")


def bytes_read() -> int:
    stats = json.loads(gdal.NetworkStatsGetAsSerializedJSON() or "{}")
    return int(stats.get("methods", {}).get("GET", {}).get("downloaded_bytes", 0))


def run_task(plan: dict, work: Path) -> None:
    if os.environ.get(gcs.BATCH_ENV) != "1":
        raise SystemExit("This runs as a Batch task in europe-west1. From this computer: python stats/run.py submit ...")
    work.mkdir(parents=True, exist_ok=True)
    gdal.SetCacheMax(GDAL_CACHE)
    gdal.SetConfigOption("GDAL_HTTP_MAX_RETRY", "5")
    gdal.SetConfigOption("GDAL_HTTP_RETRY_DELAY", "2")
    gdal.SetConfigOption("CPL_VSIL_NETWORK_STATS_ENABLED", "YES")
    if (plan.get("count_plan") or plan).get("columns") == "pressure":
        gdal.SetCacheMax(PRESSURE_GDAL_CACHE)
        gdal.SetConfigOption("CPL_VSIL_CURL_CACHE_SIZE", str(PRESSURE_CURL_CACHE))
    {"count": run_count, "check": run_check, "load": run_load}[plan["mode"]](plan, work)


# --------------------------------------------------------------------------
# Laptop
# --------------------------------------------------------------------------

BOUNDARIES_SQL = """
with vc as (
  select distinct on (boundary_id) boundary_id, measured_value, checked_at
  from public.boundary_checks where check_id = 'vertex_count'
  order by boundary_id, checked_at desc
)
select b.id::text as boundary_id, b.place_id::text as place_id, b.version_number as version, p.place_type_id,
  b.source_id,
  b.area_km2, b.bbox_west, b.bbox_south, b.bbox_east, b.bbox_north, vc.measured_value as vertices,
  vc.checked_at::text as vertex_checked_at
from public.place_boundaries b
join public.places p on p.id = b.place_id
join vc on vc.boundary_id = b.id
where b.is_current and b.stats_eligibility = 'eligible' and p.publication_status = 'published'
  and vc.measured_value <= {cap} {only}
order by b.id
"""


def run_name(pilot: bool, kind: str | None = None) -> str:
    name = f"{kind or KIND}-{'002' if SWEEP else '001'}"
    return f"{name}-pilot" if pilot else name


def read_covered() -> set[str]:
    body = batch.read_record(COVERS + "covers.json")
    if body is None:
        raise SystemExit("covers.json is missing")
    return set(body["boundaries"])


def work_dir(pilot: bool) -> Path:
    return WORK / run_name(pilot)


def command_select(pilot: bool) -> None:
    if SWEEP:
        return command_select_sweep(pilot)
    only = ""
    if pilot:
        stored = json.loads((ledger.DATA / "sa-stored.json").read_text())
        only = "and b.place_id in (" + ", ".join(f"'{row['place_id']}'" for row in stored) + ")"
    rows = ledger.query(BOUNDARIES_SQL.format(cap=VERTEX_CAP, only=only))
    latest = max(r["vertex_checked_at"] for r in rows)
    selection = selection_of(rows, VERTEX_CAP, f"latest vertex_count, checked by {latest}", pilot)
    selection["selected_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    folder = work_dir(pilot)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "boundaries.json").write_text(json.dumps(rows) + "\n")
    (folder / "selection.json").write_text(json.dumps(selection, indent=1) + "\n")
    print(json.dumps(selection, indent=1))


def command_select_sweep(pilot: bool) -> None:
    folder = work_dir(pilot)
    folder.mkdir(parents=True, exist_ok=True)
    if KIND != "ledger":
        # The same boundaries as the ledger sweep, so both runs count the same places.
        source = WORK / run_name(pilot, "ledger")
        for name in ("boundaries.json", "selection.json"):
            (folder / name).write_text((source / name).read_text())
        print(f"{KIND} sweep: the {len(json.loads((folder / 'boundaries.json').read_text()))} boundaries of {source.name}")
        return
    covered = read_covered()
    rows = sweep_rows(ledger.query(BOUNDARIES_SQL.format(cap=VERTEX_CAP, only="")), covered, pilot)
    if not rows:
        raise SystemExit("covers.json holds every selected boundary: nothing to sweep")
    latest = max(r["vertex_checked_at"] for r in rows)
    selection = selection_of(rows, VERTEX_CAP, f"latest vertex_count, checked by {latest}", False)
    selection["sweep"] = f"not in covers.json, which held {len(covered):,} boundaries"
    if pilot:
        selection["pilot"] = f"the sweep's boundaries of source {SWEEP_PILOT_SOURCE}"
    selection["selected_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    (folder / "boundaries.json").write_text(json.dumps(rows) + "\n")
    (folder / "selection.json").write_text(json.dumps(selection, indent=1) + "\n")
    print(json.dumps(selection, indent=1))


def code_commit() -> str:
    dirty = subprocess.run(["git", "status", "--porcelain", "stats", "cookbook", "sprout", "tiles"], cwd=ROOT,
                           check=True, text=True, capture_output=True).stdout.strip()
    if dirty:
        raise SystemExit("commit stats/, cookbook/, sprout/ and tiles/ first, so the stored commit is what ran")
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, text=True, capture_output=True).stdout.strip()


def job_config(prefix: str, tasks: int, parallel: int, shape: dict = SHAPE) -> dict:
    config = batch.batch_job(prefix, tasks, "stats/run.py", CODE_FILES, parallel, shape)
    install = (
        "apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-pip\n"
        "grep -v '^pyarrow' /tmp/in/stats/requirements.txt > /tmp/requirements.txt\n"
        f"python3 -m pip install -q --break-system-packages -r /tmp/requirements.txt -r /tmp/in/cookbook/requirements.txt '{PYARROW}'\n"
    )
    command = "python3 /tmp/in/stats/run.py run --plan /tmp/in/plan.json --work /tmp/work\n"
    container = config["taskGroups"][0]["taskSpec"]["runnables"][0]["container"]
    container["commands"] = ["-c", "set -eu\n" + batch.bootstrap(prefix, CODE_FILES) + install + command]
    return config


def check_places(boundaries: list[dict], pilot: bool) -> dict:
    """20 places from small to large for the direct count, and 5 for the per-column rim pass of the sample.

    The pilot takes South Africa's places up to Kruger. The full run takes places outside South Africa up to
    5,000 km2 for the direct count, and ecoregions for the rim pass.
    """
    if pilot or SWEEP:
        pool = sorted(boundaries, key=lambda b: float(b["area_km2"]))
        rim = pool[-5:]
    else:
        pool = sorted((b for b in boundaries if b["place_type_id"] != "ecoregion" and float(b["area_km2"]) <= 5000
                       and not (16 <= float(b["bbox_west"]) <= 33 and -35 <= float(b["bbox_south"]) <= -22)),
                      key=lambda b: float(b["area_km2"]))
        eco = sorted((b for b in boundaries if b["place_type_id"] == "ecoregion"), key=lambda b: float(b["vertices"]))
        rim = [eco[round(i * (len(eco) - 1) / 4)] for i in range(5)]
    direct = [pool[round(i * (len(pool) - 1) / 19)] for i in range(20)]
    direct_ids = list(dict.fromkeys(b["boundary_id"] for b in direct))  # a small sweep repeats places
    return {"direct": direct_ids, "rim_pass": [b["boundary_id"] for b in rim]}


def submit(plan: dict, name: str, tasks: int, parallel: int, approved: bool, shape: dict = SHAPE) -> None:
    prefix = f"{SCRATCH}jobs/{name}/"
    config = job_config(prefix, tasks, parallel, shape)
    folder = work_dir(plan.get("pilot", False))
    (folder / "jobs").mkdir(parents=True, exist_ok=True)
    plan_path = folder / "jobs" / f"{name}-plan.json"
    plan_path.write_text(json.dumps(plan) + "\n")
    recipe_path = folder / "jobs" / "recipe.json"
    recipe_path.write_text(json.dumps({"cell_deg": CELL_DEG, "method": METHOD_ID}) + "\n")
    config_path = folder / "jobs" / f"{name}.json"
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    print(f"status: gcloud batch jobs describe {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"tasks:  gcloud batch tasks list --job={name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"cancel: gcloud batch jobs delete {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    if not approved:
        print("not submitted: pass --approved once the cost is approved")
        return
    for relative in CODE_FILES:
        gcs.upload_with_gcloud(ROOT / relative, prefix + "code/" + relative)
    gcs.upload_with_gcloud(recipe_path, prefix + "code/recipe.json")
    gcs.upload_with_gcloud(plan_path, prefix + "code/plan.json")
    gcs.gcloud(["batch", "jobs", "submit", name, f"--location={gcs.REGION}", f"--config={config_path}"])
    print(f"submitted {name}", flush=True)


def count_plan(pilot: bool) -> dict:
    folder = work_dir(pilot)
    path = folder / "plan.json"
    if path.exists():
        return json.loads(path.read_text())
    rows = json.loads((folder / "boundaries.json").read_text())
    selection = json.loads((folder / "selection.json").read_text())
    groups = plan_groups(rows, 1 if pilot else (sweep_tasks(rows) if SWEEP else TASKS))
    stamp = datetime.now(timezone.utc)
    plan = {
        "mode": "count", "run": run_name(pilot), "pilot": pilot, "columns": KIND, "sweep": SWEEP,
        "job": f"{run_name(pilot)}-count-{stamp:%Y%m%d%H%M}",
        "submitted": stamp.isoformat(timespec="seconds"),
        "code": code_commit(), "selection": selection, "groups": groups,
        "boundaries": {r["boundary_id"]: {"place_id": r["place_id"], "version": r["version"]} for r in rows},
    }
    path.write_text(json.dumps(plan) + "\n")
    return plan


def rerun_plan(plan: dict, only: list[int]) -> dict:
    """The count plan cut to the chosen groups. Each task keeps its group's name, so its record and files do too."""
    return {**plan, "groups": [plan["groups"][i] for i in only], "group_names": [group_name(i) for i in only],
            "rerun_of": plan["job"], "rerun_code": code_commit()}


def command_submit(pilot: bool, approved: bool, check: bool, load: bool, only: list[int] | None = None) -> None:
    folder = work_dir(pilot)
    if load:
        if pilot:
            raise SystemExit("the pilot is not loaded")
        plan = {"mode": "load", "run": run_name(False), "pilot": False, "count_plan": count_plan(False)}
        name = f"{run_name(False)}-load-{datetime.now(timezone.utc):%Y%m%d%H%M}"
        print(f"job {name}: one task, {len(plan['count_plan']['boundaries']):,} boundaries into place_stats")
        submit(plan, name, 1, 1, approved)
        return
    if check:
        rows = json.loads((folder / "boundaries.json").read_text())
        stamp = datetime.now(timezone.utc)
        name = f"{run_name(pilot)}-check-{stamp:%Y%m%d%H%M}"
        plan = {"mode": "check", "run": run_name(pilot), "pilot": pilot, "columns": KIND, "check_name": name,
                "check": check_places(rows, pilot)}
        if KIND == "pressure" and not pilot:
            plan["check"]["rim_pass"] = []  # the pilot's rim passes agreed; an ecoregion's rim read once a year costs about $0.2
        (folder / "check-plan.json").write_text(json.dumps(plan, indent=1) + "\n")
        print(f"job {name}: {len(plan['check']['direct'])} direct counts, {len(plan['check']['rim_pass'])} rim passes")
        submit(plan, name, 1, 1, approved)
        return
    # A rerun is the same submit: a group whose record is written is skipped.
    plan = count_plan(pilot)
    if only:
        rerun = rerun_plan(plan, only)
        name = f"{run_name(pilot)}-count-rerun-{datetime.now(timezone.utc):%Y%m%d%H%M}"
        print(f"job {name}: groups {', '.join(rerun['group_names'])}, "
              f"{sum(len(g) for g in rerun['groups']):,} boundaries, spot {RERUN_SHAPE['machine']}, "
              f"{min(len(only), PARALLEL)} at a time, code {rerun['rerun_code'][:7]}")
        submit(rerun, name, len(only), PARALLEL, approved, PRESSURE_SHAPE if KIND == "pressure" else RERUN_SHAPE)
        return
    sizes = [len(g) for g in plan["groups"]]
    shape = SWEEP_SHAPE if SWEEP and not pilot else (PRESSURE_SHAPE if KIND == "pressure" else SHAPE)
    print(f"job {plan['job']}: {len(sizes)} task(s), {sum(sizes):,} boundaries, spot {shape['machine']}, "
          f"{min(len(sizes), PARALLEL)} at a time, code {plan['code'][:7]}")
    print(f"output: {run_prefix(plan)} and {covers_prefix(plan)}")
    submit(plan, plan["job"], len(sizes), PARALLEL, approved, shape)


def _fetch_records(plan: dict, dest: Path) -> dict:
    dest.mkdir(parents=True, exist_ok=True)
    for old in dest.glob("*.json"):
        old.unlink()
    listing = subprocess.run(["gcloud", "storage", "ls", f"{run_prefix(plan)}groups/*.json", f"--project={gcs.PROJECT}"],
                             text=True, capture_output=True)
    if listing.returncode == 0 and listing.stdout.strip():
        gcs.gcloud(["storage", "cp", f"{run_prefix(plan)}groups/*.json", str(dest)])
    return {p.stem: json.loads(p.read_text()) for p in sorted(dest.glob("*.json"))}


def command_records(pilot: bool) -> dict:
    plan = count_plan(pilot)
    records = _fetch_records(plan, work_dir(pilot) / "groups")
    summary = {
        "groups": f"{len(records)} of {len(plan['groups'])}",
        "boundaries": sum(r["boundaries"] for r in records.values()),
        "counted": sum(r["counted"] for r in records.values()),
        "issues": sum(len(r["issues"]) for r in records.values()),
        "rows": sum(r["rows"] for r in records.values()),
        "bytes": {k: sum(r["bytes"][k] for r in records.values()) for k in ("counts", "covers", "index")},
        "seconds": round(sum(r["seconds"] for r in records.values()), 1),
        "seconds_max": max((r["seconds"] for r in records.values()), default=0),
        "peak_memory_bytes_max": max((r["peak_memory_bytes"] for r in records.values()), default=0),
        "rim_pixels": sum(r["rim_pixels"] for r in records.values()),
        "bytes_read": sum(r.get("bytes_read", 0) for r in records.values()),
    }
    print(json.dumps(summary, indent=1))
    return summary


def read_parquet(path: Path):
    """Read from bytes: with GDAL loaded first, pyarrow's local filesystem can refuse to register."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    return pq.read_table(pa.BufferReader(path.read_bytes()))


def local_counts(plan: dict) -> dict:
    """{boundary id: {column id: [band values]}} from the run's counts."""
    folder = work_dir(plan["pilot"]) / "counts"
    folder.mkdir(parents=True, exist_ok=True)
    gcs.gcloud(["storage", "cp", f"{run_prefix(plan)}counts/*.parquet", str(folder)])
    order = {c.id: [n for n, _ in c.bands] for c in columns_of(plan)}
    out: dict = {bid: {cid: [0.0] * len(names) for cid, names in order.items()} for bid in counted_ids(plan)}
    for path in sorted(folder.glob("*.parquet")):
        t = read_parquet(path).to_pydict()
        for bid, cid, band, value in zip(t["boundary_id"], t["column"], t["band"], t["value"]):
            out.setdefault(bid, {}).setdefault(cid, [0.0] * len(order[cid]))[order[cid].index(band)] = value
    return out


def counted_ids(plan: dict) -> set[str]:
    """The boundaries the run counted: a pressure run stores no row for a zero, so a counted place may have none."""
    records = _fetch_records(plan, work_dir(plan["pilot"]) / "groups")
    failed = {i["boundary_id"] for r in records.values() for i in r["issues"]}
    return {bid for ids in plan["groups"] for bid in ids if bid not in failed}


def compare_check(plan: dict, counts: dict) -> list[dict]:
    folder = work_dir(plan["pilot"])
    check_plan = json.loads((folder / "check-plan.json").read_text())
    local = folder / "check.json"
    gcs.gcloud(["storage", "cp", f"{run_prefix(plan)}check/{check_plan['check_name']}.json", str(local)])
    checked = json.loads(local.read_text())
    bad = []
    for bid, entry in checked.items():
        for kind in ("direct", "rim_pass"):
            for cid, want in entry.get(kind, {}).items():
                got = counts[bid][cid]
                for i, (w, g) in enumerate(zip(want, got)):
                    if not ledger.agrees(g, w):
                        bad.append({"boundary_id": bid, "check": kind, "column": cid, "band": i, "ledger": g, "check_value": w})
    print(f"{len(checked)} checked places: {len(bad)} values outside the tolerance")
    return bad


def pressure_pilotcheck(plan: dict, counts: dict) -> None:
    """The direct counts and rim passes, and each place's classes summing to the same area in every year."""
    uneven = []
    for bid, by_col in counts.items():
        totals = [sum(by_col[f"pressure-{y}-v1"]) for y in PRESSURE_YEARS]
        if not all(ledger.agrees(t, totals[0]) for t in totals):
            uneven.append({"boundary_id": bid, "totals": totals})
    rows = sum(1 for by_col in counts.values() for vals in by_col.values() for v in vals if v)
    cells = sum(len(vals) for by_col in counts.values() for vals in by_col.values())
    summary = {"boundaries": len(counts), "rows": rows, "rows_if_zeros_kept": cells, "uneven_years": uneven,
               "check_failures": compare_check(plan, counts), "records": command_records(True)}
    (work_dir(True) / "pilotcheck.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps({k: (len(v) if k in ("uneven_years", "check_failures") else v) for k, v in summary.items()
                      if k != "records"}, indent=1))


def command_pilotcheck() -> None:
    plan = count_plan(True)
    counts = local_counts(plan)
    if plan.get("columns") == "pressure":
        return pressure_pilotcheck(plan, counts)
    rows_each = {len([v for vals in by_col.values() for v in vals]) for by_col in counts.values()}
    # Cropland 2024 against the corrected counts of the ledger sample, where the boundary is the one it counted.
    # A sweep's places are not in the South Africa sample: only the direct counts check it.
    sample, stored = [], {}
    if not plan.get("sweep"):
        sample = json.loads((ledger.DATA / "results" / "cropland.json").read_text())["corrected-0.01"]["places"]
        stored = {r["place_id"]: r["boundary_id"] for r in json.loads((ledger.DATA / "sa-stored.json").read_text())}
    by_place = {v["place_id"]: bid for bid, v in plan["boundaries"].items()}
    crop_bad, compared = [], 0
    for place in sample:
        bid = by_place.get(place["place_id"])
        if bid is None or bid != stored[place["place_id"]] or bid not in counts:
            continue
        compared += 1
        valid, crops = counts[bid]["cropland-2024-v2"]
        if not (ledger.agrees(crops, place["crops"]) and ledger.agrees(valid, place["valid"])):
            crop_bad.append({"place": place["name"], "crops": crops, "sample_crops": place["crops"],
                             "valid": valid, "sample_valid": place["valid"]})
    check_bad = compare_check(plan, counts)
    summary = {"boundaries": len(counts), "rows_a_boundary": sorted(rows_each), "cropland_compared": compared,
               "cropland_failures": crop_bad, "check_failures": check_bad, "records": command_records(True)}
    (work_dir(True) / "pilotcheck.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps({k: (len(v) if k.endswith("failures") else v) for k, v in summary.items() if k != "records"}, indent=1))


def command_check() -> None:
    plan = count_plan(False)
    counts = local_counts(plan)
    bad = compare_check(plan, counts)
    rows_each = {len([v for vals in by_col.values() for v in vals]) for by_col in counts.values()}
    summary = {"boundaries": len(counts), "rows_a_boundary": sorted(rows_each), "check_failures": bad}
    (work_dir(False) / "check-result.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps({**summary, "check_failures": len(bad)}, indent=1))


def command_collect() -> None:
    """covers.json: the boundaries the covers hold, with the file of each, so a later run skips them."""
    if KIND != "ledger":
        raise SystemExit("only the ledger run writes covers")
    plan = count_plan(False)
    records = _fetch_records(plan, work_dir(False) / "groups")
    if len(records) != len(plan["groups"]):
        raise SystemExit("not every group has a record")
    failed = {i["boundary_id"] for r in records.values() for i in r["issues"]}
    files = {}
    for index, ids in enumerate(plan["groups"]):
        for bid in ids:
            if bid not in failed:
                files[bid] = {"version": plan["boundaries"][bid]["version"],
                              "file": f"boundaries/{plan['run']}-{group_name(index)}.parquet"}
    body = {"cell_deg": CELL_DEG, "grid": {"origin": [ledger.ORIGIN_X, ledger.ORIGIN_Y], "cell_pixels": K},
            "index": "index/<block>/*.parquet: cell_row, cell_col, boundary_id, version, sorted by cell",
            "code": plan["code"], "boundaries": files}
    if SWEEP:
        old = batch.read_record(COVERS + "covers.json")
        if old is None:
            raise SystemExit("covers.json is missing")
        body = merged_covers(old, files)
        body["sweeps"][-1].update({"run": plan["run"], "code": plan["code"]})
    local = work_dir(False) / "covers.json"
    local.write_text(json.dumps(body) + "\n")
    gcs.upload_with_gcloud(local, COVERS + "covers.json")
    print(f"covers.json: {len(body['boundaries']):,} boundaries, {len(files):,} from {plan['run']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("select", "submit", "run", "records", "pilotcheck", "check", "collect"))
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--columns", choices=sorted(COLUMN_SETS), default="ledger", help="the ledger run, or task 07's pressure run")
    parser.add_argument("--sweep", action="store_true", help="run <columns>-002: what covers.json does not hold yet")
    parser.add_argument("--approved", action="store_true")
    parser.add_argument("--check", action="store_true", help="submit: the direct counts of the check places")
    parser.add_argument("--load", action="store_true", help="submit: the rows into the hosted database")
    parser.add_argument("--groups", help="submit: rerun only these count groups, comma separated, on more memory")
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--work", type=Path, default=Path("/tmp/work"))
    parser.add_argument("--recipe", type=Path)  # the shared bootstrap's layout; not used
    args = parser.parse_args()
    global KIND, SWEEP
    KIND = args.columns
    SWEEP = args.sweep
    if args.command == "select":
        command_select(args.pilot)
    elif args.command == "submit":
        only = [int(i) for i in args.groups.split(",")] if args.groups else None
        command_submit(args.pilot, args.approved, args.check, args.load, only)
    elif args.command == "run":
        run_task(json.loads(args.plan.read_text()), args.work)
    elif args.command == "records":
        command_records(args.pilot)
    elif args.command == "pilotcheck":
        command_pilotcheck()
    elif args.command == "check":
        command_check()
    else:
        command_collect()


if __name__ == "__main__":
    main()
