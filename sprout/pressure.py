#!/usr/bin/env python3
"""The dominant-pressure sprout and its tallies (Stats Ledger task 07).

The recipe is cookbook/recipes/pressure-2015-2025-v1.yaml. For each pixel and each year from 2015 to 2025, the class
is the first pressure present in the recipe's order (built, mines, oil and gas sites, power sites, dams and
reservoirs, roads, railways, power lines, pipelines, water works, cropland, tree loss since 2001). Without one, it is
water or Old-growth from Hansen's datamask, or nodata (255) where the datamask has none.

- Snapshot layers count in every year. Mines, oil and gas sites, dams (sprout v4) and pipelines count from their
  `since` year, and every year when undated. Cropland 2025 is the 2024 sprout. Built is a share of at least 0.2.
- Cropland applies the remove corrections of its year from its -v4 recipe's snapshot. Mines applies the approved
  corrections of its recipe's snapshot in the years each one names: an `add` is a mine, a `remove` is not, and
  `remove` wins where both meet.
- An area is read once, in strips of whole 0.01 degree cells. Each strip gives the 11 year bands of the sprout and,
  from the same classes, the strip's rows of the 11 ledger columns pressure-<year>-v1 (one band a class, km2), so
  a tally equals stats/tallies.py over the sprout (ledger.pressure_column).

  python sprout/pressure.py window kruger-south ...   the task 03 windows, from data/ledger-sample/ and
                                                       data/pressure-sample/; writes data/pressure-sample/results/
  python sprout/pressure.py check kruger-south ...    the window sprouts through ledger.pressure_column: tallies
                                                       and every window place against a direct count
  python sprout/pressure.py submit --pilot [--approved]   the five tally pilot blocks, into scratch
  python sprout/pressure.py pilotcheck                 the pilot against the laptop windows, and its records
  python sprout/pressure.py submit [--approved]        every block
  python sprout/pressure.py records [--pilot]          totals of the block records, with the bytes each block read
  python sprout/pressure.py collect                    the sprout VRT and STAC, and each year's tally VRT and tally.json
  python sprout/pressure.py fullcheck                  the windows through the published VRTs against the laptop windows
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def _load(name: str, path: Path):
    module = sys.modules.get(name)
    if module is None:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return module


tallies = _load("tallies", ROOT / "stats" / "tallies.py")
ledger = tallies.ledger
gdal = tallies.gdal

RECIPE = ledger.load(ledger.PRESSURE_RECIPE)
FIRST, LAST = int(RECIPE["years"]["first"]), int(RECIPE["years"]["last"])
YEARS = tuple(range(FIRST, LAST + 1))
CODE = {name: int(code) for code, name in RECIPE["classes"].items()}
NAMES = [name for _code, name in sorted((int(c), n) for c, n in RECIPE["classes"].items())]
NODATA = int(RECIPE["nodata"])
NONE = 255  # inside classify: no pressure yet
CROP_FIRST, CROP_LAST = int(RECIPE["inputs"]["cropland"]["first"]), int(RECIPE["inputs"]["cropland"]["last"])
DATED = tuple(RECIPE["rules"]["dated"])
STATIC = ("power_sites", "roads", "railways", "power_lines", "water_works")
MASK = RECIPE["rules"]["datamask"]
K = tallies.K
STRIP_CELLS = 8  # 320 rows: whole 0.01 degree cells; 16 peaked at 6.85 GB of 7,000 MiB in the pilot
SAMPLE = ROOT / "data" / "pressure-sample"
NO_YEAR = 9999

_buildings = ledger.load(RECIPE["inputs"]["built"])["sprout"]["bands"]["share"]
BUILT_FLOOR = round(float(RECIPE["rules"]["built_share_floor"]) * float(_buildings["scale"]))
BUILT_NODATA = int(_buildings["nodata"])
_crop_values = ledger.load(f"cropland-{CROP_LAST}-v4")["sprout"]["values"]
CROP, CROP_NODATA = int(_crop_values["cropland"]), int(_crop_values["nodata"])
_hansen = ledger.load(RECIPE["inputs"]["hansen"])
COVER_THRESHOLD = int(_hansen["loss"]["treecover_threshold_percent"])
SINCE_OFFSET = 1900


# ---- inputs -------------------------------------------------------------------------


def inputs() -> dict[str, tuple]:
    """Every input as (path or "hansen", band or layer)."""
    out = {f"crop_{y}": (ledger.load(f"cropland-{y}-v4")["sprout"]["path"], 1) for y in range(CROP_FIRST, CROP_LAST + 1)}
    out["built"] = (ledger.vrt_of(ledger.load(RECIPE["inputs"]["built"])), 1)
    for name in (*DATED, *STATIC):
        vrt = ledger.vrt_of(ledger.load(RECIPE["inputs"][name]))
        out[name] = (vrt, 1)
        if name in DATED:
            out[f"{name}_since"] = (vrt, 2)
    out["loss"] = ("hansen", "lossyear")
    out["cover"] = ("hansen", "treecover2000")
    out["datamask"] = ("hansen", "datamask")
    return out


@dataclass
class Fixes:
    """The corrections that apply, as ledger.column_fixes chose them."""

    crop: dict  # year -> [Correction] (remove)
    mines: list  # [Correction] with their years


def load_fixes(read_text) -> Fixes:
    """read_text(gs path) -> the snapshot's text. Each snapshot is checked against its recipe's SHA-256."""
    crop = {}
    for year in range(CROP_FIRST, CROP_LAST + 1):
        column = ledger.crop_column(year)
        item = ledger.load(column.corrections)["corrections"]
        crop[year] = ledger.column_fixes(column, read_text(item["path"]), item["sha256"])
    mines_column = ledger.any_column(RECIPE["inputs"]["mines"])
    item = ledger.load(mines_column.corrections)["corrections"]
    mines = ledger.column_fixes(mines_column, read_text(item["path"]), item["sha256"])
    return Fixes(crop, mines)


def strip_masks(fixes: Fixes | None, row0: int, col0: int, rows: int, cols: int) -> dict:
    """("crop", year), ("mines_add", year) and ("mines_remove", year) -> boolean mask, only where a correction touches."""
    if fixes is None:
        return {}
    west = ledger.ORIGIN_X + col0 * ledger.PIXEL
    north = ledger.ORIGIN_Y - row0 * ledger.PIXEL
    bounds = (west, north - rows * ledger.PIXEL, west + cols * ledger.PIXEL, north)
    transform = (west, ledger.PIXEL, 0, north, 0, -ledger.PIXEL)
    out = {}

    def mask(items):
        return ledger.corrections.inside([item.geometry for item in items], transform, cols, rows)

    for year, items in fixes.crop.items():
        here = ledger.corrections.touching(items, bounds, margin=0.0)
        if here:
            out[("crop", year)] = mask(here)
    here = ledger.corrections.touching(fixes.mines, bounds, margin=0.0)
    for year in YEARS:
        for action in ("add", "remove"):
            items = [item for item in here if item.action == action and year in item.years]
            if items:
                out[(f"mines_{action}", year)] = mask(items)
    return out


# ---- the classes --------------------------------------------------------------------


def first_year(present: np.ndarray, since: np.ndarray) -> np.ndarray:
    """The first year a pixel counts: 0 when undated, NO_YEAR where the layer is absent."""
    year = np.where(since == 0, 0, since.astype(np.uint16) + SINCE_OFFSET)
    return np.where(present, year, NO_YEAR).astype(np.uint16)


def _take(out: np.ndarray, present: np.ndarray, code: int) -> None:
    """Lower codes come first in the order, so a pixel keeps the smallest code present."""
    np.minimum(out, np.where(present, np.uint8(code), np.uint8(NONE)), out=out)


def classify(x: dict, masks: dict | None = None, years=YEARS) -> np.ndarray:
    """The class of every pixel in each year: (years, rows, cols) uint8."""
    masks = masks or {}
    shape = x["datamask"].shape
    static = np.full(shape, NONE, np.uint8)
    _take(static, (x["built"] >= BUILT_FLOOR) & (x["built"] != BUILT_NODATA), CODE["built"])
    for name in STATIC:
        _take(static, x[name] != 0, CODE[name])
    dm = x["datamask"]
    rest = np.where(dm == MASK["land"], CODE["none"], np.where(dm == MASK["water"], CODE["water"], NODATA)).astype(np.uint8)
    # Most pixels hold no layer that changes by year, and their class is the same every year. Only the others are
    # worked out year by year, as one-dimensional arrays. Built comes first, so it never changes.
    varying = x["loss"] > 0
    for name in DATED:
        varying |= x[name] != 0
    for year in range(CROP_FIRST, CROP_LAST + 1):
        varying |= x[f"crop_{year}"] == CROP
    for key, mask in masks.items():
        if key[0] == "mines_add":
            varying |= mask
    varying &= static != CODE["built"]
    fixed = np.where(static == NONE, rest, static)
    out = np.broadcast_to(fixed, (len(years), *shape)).copy()
    idx = np.flatnonzero(varying)
    if idx.size == 0:
        return out

    def flat(a):
        return a.ravel()[idx]

    since = {name: first_year(flat(x[name]) != 0, flat(x[f"{name}_since"])) for name in DATED}
    cover = flat(x["cover"])
    loss_code = flat(x["loss"])
    loss = np.where((loss_code > 0) & (cover >= COVER_THRESHOLD), loss_code.astype(np.uint16) + 2000, NO_YEAR)
    crops = {year: flat(x[f"crop_{year}"]) == CROP for year in range(CROP_FIRST, CROP_LAST + 1)}
    fmasks = {key: flat(mask) for key, mask in masks.items()}
    static_v, rest_v = flat(static), flat(rest)
    for i, year in enumerate(years):
        m = static_v.copy()
        for name in DATED:
            present = since[name] <= year
            if name == "mines":
                if ("mines_add", year) in fmasks:
                    present = present | fmasks[("mines_add", year)]
                if ("mines_remove", year) in fmasks:
                    present = present & ~fmasks[("mines_remove", year)]
            _take(m, present, CODE[name])
        crop_year = min(year, CROP_LAST)
        crop = crops[crop_year]
        if ("crop", crop_year) in fmasks:
            crop = crop & ~fmasks[("crop", crop_year)]
        _take(m, crop, CODE["cropland"])
        _take(m, loss <= year, CODE["tree_loss"])
        out[i].ravel()[idx] = np.where(m == NONE, rest_v, m)
    return out


def reference_class(x: dict, r: int, c: int, year: int, masks: dict | None = None) -> int:
    """One pixel, one year, written out as the Design reads: the slow check of classify."""
    masks = masks or {}

    def dated(name):
        v, s = int(x[name][r, c]), int(x[f"{name}_since"][r, c])
        return v != 0 and (s == 0 or s + SINCE_OFFSET <= year)

    mine = dated("mines")
    if ("mines_add", year) in masks and masks[("mines_add", year)][r, c]:
        mine = True
    if ("mines_remove", year) in masks and masks[("mines_remove", year)][r, c]:
        mine = False
    crop_year = min(year, CROP_LAST)
    crop = int(x[f"crop_{crop_year}"][r, c]) == CROP and not (("crop", crop_year) in masks and masks[("crop", crop_year)][r, c])
    share = int(x["built"][r, c])
    order = [
        ("built", share != BUILT_NODATA and share >= BUILT_FLOOR),
        ("mines", mine),
        ("oil_gas_sites", dated("oil_gas_sites")),
        ("power_sites", int(x["power_sites"][r, c]) != 0),
        ("dams", dated("dams")),
        ("roads", int(x["roads"][r, c]) != 0),
        ("railways", int(x["railways"][r, c]) != 0),
        ("power_lines", int(x["power_lines"][r, c]) != 0),
        ("pipelines", dated("pipelines")),
        ("water_works", int(x["water_works"][r, c]) != 0),
        ("cropland", crop),
        ("tree_loss", 0 < int(x["loss"][r, c]) <= year - 2000 and int(x["cover"][r, c]) >= COVER_THRESHOLD),
    ]
    for name, present in order:
        if present:
            return CODE[name]
    dm = int(x["datamask"][r, c])
    return CODE["none"] if dm == MASK["land"] else CODE["water"] if dm == MASK["water"] else NODATA


def layer_present(x: dict, year: int, masks: dict | None = None) -> dict[str, np.ndarray]:
    """Each pressure on its own in a year, for the check that no class is larger than its layer."""
    masks = masks or {}
    out = {"built": (x["built"] >= BUILT_FLOOR) & (x["built"] != BUILT_NODATA)}
    for name in STATIC:
        out[name] = x[name] != 0
    for name in DATED:
        out[name] = first_year(x[name] != 0, x[f"{name}_since"]) <= year
    if ("mines_add", year) in masks:
        out["mines"] = out["mines"] | masks[("mines_add", year)]
    if ("mines_remove", year) in masks:
        out["mines"] = out["mines"] & ~masks[("mines_remove", year)]
    crop_year = min(year, CROP_LAST)
    out["cropland"] = x[f"crop_{crop_year}"] == CROP
    if ("crop", crop_year) in masks:
        out["cropland"] = out["cropland"] & ~masks[("crop", crop_year)]
    out["tree_loss"] = (x["loss"] > 0) & (x["loss"].astype(np.int32) <= year - 2000) & (x["cover"] >= COVER_THRESHOLD)
    return out


def class_index(classes: np.ndarray) -> np.ndarray:
    """A class code's ledger band (code order), and len(NAMES) for nodata."""
    lut = np.full(256, len(NAMES), dtype=np.int64)
    for index, name in enumerate(NAMES):
        lut[CODE[name]] = index
    return lut[classes]


_LUT = np.full(256, len(NAMES), np.uint32)
for _index, _name in enumerate(NAMES):
    _LUT[CODE[_name]] = _index


def strip_tally(classes: np.ndarray, areas: np.ndarray, k: int = K) -> np.ndarray:
    """(years, classes, cell rows, cell cols) km2 of one strip of whole cells. The pixels of each class are counted
    per row and cell, then weighted by the row's pixel area, which is constant along a row (as ledger.tally does)."""
    years, rows, cols = classes.shape
    take, ncc, nb = rows // k, cols // k, len(NAMES)
    base = (np.arange(rows, dtype=np.uint32)[:, None] * ncc + (np.arange(cols, dtype=np.uint32) // k)[None, :]) * (nb + 1)
    out = np.empty((years, nb, take, ncc))
    for i in range(years):
        counts = np.bincount((base + _LUT[classes[i]]).ravel(), minlength=rows * ncc * (nb + 1))
        counts = counts.reshape(rows, ncc, nb + 1)[:, :, :nb]
        out[i] = (counts * areas[:, None, None]).reshape(take, k, ncc, nb).sum(axis=1).transpose(2, 0, 1)
    return out


# ---- reading and writing ------------------------------------------------------------


class Inputs:
    """The inputs over one area, by global pixel rows and columns. A missing input reads as 0."""

    def __init__(self, files: dict, row0: int, col0: int, rows: int, cols: int):
        self.row0, self.col0, self.rows, self.cols = row0, col0, rows, cols
        self.sets = {}
        for name, item in files.items():
            if item is None:
                self.sets[name] = None
                continue
            path, band = item
            ds = gdal.Open(str(path))
            left, dx, _, top, _, dy = ds.GetGeoTransform()
            if abs(dx - ledger.PIXEL) > 1e-12 or abs(dy + ledger.PIXEL) > 1e-12:
                raise ValueError(f"{path} is not on the sprout grid")
            r0, c0 = ledger.pixel_row(top), ledger.pixel_col(left)
            if row0 < r0 or col0 < c0 or row0 + rows > r0 + ds.RasterYSize or col0 + cols > c0 + ds.RasterXSize:
                raise ValueError(f"{name}: {path} does not cover the area")
            self.sets[name] = (ds, band, r0, c0)

    def read(self, row0: int, rows: int) -> dict:
        out = {}
        for name, item in self.sets.items():
            if item is None:
                out[name] = np.zeros((rows, self.cols), np.uint8)
                continue
            ds, band, r0, c0 = item
            out[name] = ds.GetRasterBand(band).ReadAsArray(self.col0 - c0, row0 - r0, self.cols, rows)
        return out


def raw_dataset(dest: Path, row0: int, col0: int, rows: int, cols: int):
    """Strips of 40 rows, band by band, so writing whole cells never rewrites a compressed block."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    ds = gdal.GetDriverByName("GTiff").Create(
        str(dest), cols, rows, len(YEARS), gdal.GDT_Byte,
        ["INTERLEAVE=BAND", f"BLOCKYSIZE={K}", "COMPRESS=DEFLATE", "ZLEVEL=1", "BIGTIFF=YES"])
    ds.SetGeoTransform((ledger.ORIGIN_X + col0 * ledger.PIXEL, ledger.PIXEL, 0, ledger.ORIGIN_Y - row0 * ledger.PIXEL, 0, -ledger.PIXEL))
    ds.SetProjection(ledger.corrections.wgs84().ExportToWkt())
    for i, year in enumerate(YEARS, start=1):
        band = ds.GetRasterBand(i)
        band.SetDescription(str(year))
        band.SetNoDataValue(NODATA)
    ds.SetMetadata({"version": RECIPE["sprout"]["id"], "classes": json.dumps({str(CODE[n]): n for n in NAMES})})
    return ds


def to_cog(raw: Path, dest: Path) -> int:
    comp = RECIPE["sprout"]["compression"]
    gdal.Translate(str(dest), str(raw), options=gdal.TranslateOptions(format="COG", creationOptions=[
        f"COMPRESS={comp['method'].upper()}", f"LEVEL={comp['level']}", "PREDICTOR=NO",
        f"BLOCKSIZE={comp['blocksize']}", "OVERVIEWS=NONE", "BIGTIFF=IF_SAFER", "NUM_THREADS=ALL_CPUS"]))
    raw.unlink()
    return dest.stat().st_size


def build_area(src: Inputs, fixes: Fixes | None, raw: Path, on_strip=None) -> dict:
    """Classify the area strip by strip into the raw sprout. Returns the tallies (years, classes, cells) as float32
    and the seconds spent reading, classifying and writing."""
    rows, cols = src.rows, src.cols
    if rows % K or cols % K or src.row0 % K or src.col0 % K:
        raise ValueError("the area is not on the 0.01 degree cells")
    out = raw_dataset(raw, src.row0, src.col0, rows, cols)
    sums = np.zeros((len(YEARS), len(NAMES), rows // K, cols // K), np.float32)
    seconds = {"read": 0.0, "classify": 0.0, "write": 0.0}
    step = STRIP_CELLS * K
    for top in range(0, rows, step):
        n = min(step, rows - top)
        t0 = time.perf_counter()
        x = src.read(src.row0 + top, n)
        t1 = time.perf_counter()
        masks = strip_masks(fixes, src.row0 + top, src.col0, n, cols)
        classes = classify(x, masks)
        areas = ledger.row_areas(src.row0 + top, n)
        if (classes != NODATA).any():  # an ocean strip has nothing to count
            sums[:, :, top // K:(top + n) // K, :] = strip_tally(classes, areas)
        t2 = time.perf_counter()
        for i in range(len(YEARS)):
            out.GetRasterBand(i + 1).WriteArray(classes[i], 0, top)
        seconds["read"] += t1 - t0
        seconds["classify"] += t2 - t1
        seconds["write"] += time.perf_counter() - t2
        if on_strip is not None:
            on_strip(x, masks, classes, areas, top)
    out = None
    return {"tallies": sums, "seconds": {k: round(v, 1) for k, v in seconds.items()}}


# ---- laptop windows -----------------------------------------------------------------


def window_files(name: str) -> dict:
    here, old = SAMPLE / name, ledger.DATA / name
    files = {f"crop_{y}": (old / f"cropland-{y}-v2--v.tif", 1) for y in range(CROP_FIRST, CROP_LAST + 1)}
    files["built"] = (old / "buildings-2023-v2--v.tif", 1)
    for key in (*DATED, *STATIC):
        recipe = RECIPE["inputs"][key]
        if key == "dams":
            files["dams"] = (here / "dams-2026-10-v4.tif", 1)
            files["dams_since"] = (here / "dams-2026-10-v4.tif", 2)
            continue
        files[key] = (old / f"{recipe}--v.tif", 1)
        if key in DATED:
            files[f"{key}_since"] = (here / f"{recipe}--since.tif", 1)
    files["loss"] = (old / "hansen-gfc-2025-v1--loss.tif", 1)
    files["cover"] = (old / "hansen-gfc-2025-v1--cover.tif", 1)
    files["datamask"] = (here / "hansen-datamask.tif", 1)
    return files


def local_text(gs_path: str) -> str:
    local = SAMPLE / "corrections" / gs_path.removeprefix("gs://")
    if not local.exists():
        local.parent.mkdir(parents=True, exist_ok=True)
        import subprocess

        subprocess.run(["gcloud", "storage", "cp", gs_path, str(local)], check=True, capture_output=True)
    return local.read_text()


def command_window(name: str, samples: int = 2000, seed: int = 7) -> dict:
    window = next(w for w in ledger.WINDOWS if w.name == name)
    row0, col0 = ledger.pixel_row(window.north), ledger.pixel_col(window.west)
    rows, cols = ledger.pixel_row(window.south) - row0, ledger.pixel_col(window.east) - col0
    files = window_files(name)
    src = Inputs(files, row0, col0, rows, cols)
    fixes = load_fixes(local_text)
    rng = np.random.default_rng(seed)
    acc = {
        "valid_km2": 0.0, "pressure_on_nodata_km2": np.zeros(len(YEARS)),
        "layer_km2": {y: {} for y in YEARS}, "class_over_layer": [], "reference_pixels": 0, "reference_differ": [],
        "dated_before_year_counted": 0, "dated_switches": {}, "overlaps": {},
    }

    def on_strip(x, masks, classes, areas, top):
        dm = x["datamask"]
        area = np.broadcast_to(areas[:, None], dm.shape)
        acc["valid_km2"] += float(area[dm != MASK["nodata"]].sum())
        for i, year in enumerate(YEARS):
            c = classes[i]
            acc["pressure_on_nodata_km2"][i] += float(area[(dm == MASK["nodata"]) & (c != NODATA)].sum())
            present = layer_present(x, year, masks)
            for layer, mask in present.items():
                acc["layer_km2"][year][layer] = acc["layer_km2"][year].get(layer, 0.0) + float(area[mask].sum())
                # A class is only ever where its layer is.
                if ((c == CODE[layer]) & ~mask).any():
                    acc["class_over_layer"].append({"year": year, "layer": layer})
            for layer in DATED:
                fy = first_year(x[layer] != 0, x[f"{layer}_since"])
                late = (fy > year) & (fy != NO_YEAR)
                if layer == "mines" and ("mines_add", year) in masks:
                    late &= ~masks[("mines_add", year)]
                acc["dated_before_year_counted"] += int((late & (c == CODE[layer])).sum())
                switched = (fy == year) & (c == CODE[layer])
                if switched.any():
                    key = f"{layer} {year}"
                    acc["dated_switches"][key] = acc["dated_switches"].get(key, 0.0) + float(area[switched].sum())
        # Where two layers meet, the pixel takes the earlier one in the order (2024).
        present = layer_present(x, 2024, masks)
        c = classes[YEARS.index(2024)]
        pairs = (("roads", "cropland"), ("built", "roads"), ("dams", "roads"), ("cropland", "tree_loss"),
                 ("roads", "tree_loss"), ("power_lines", "cropland"), ("mines", "tree_loss"))
        for a, b in pairs:
            both = present[a] & present[b]
            key = f"{a}+{b}"
            got = acc["overlaps"].setdefault(key, {"pixels": 0, "as_first": 0})
            got["pixels"] += int(both.sum())
            got["as_first"] += int((both & (c <= CODE[a])).sum())
        # The slow reference on random pixels of the strip, every year.
        h, w = dm.shape
        for r, cc in zip(rng.integers(0, h, samples), rng.integers(0, w, samples)):
            for i, year in enumerate(YEARS):
                want = reference_class(x, r, cc, year, masks)
                acc["reference_pixels"] += 1
                if int(classes[i, r, cc]) != want:
                    acc["reference_differ"].append({"row": int(top + r), "col": int(cc), "year": year,
                                                    "got": int(classes[i, r, cc]), "want": want})

    started = time.perf_counter()
    raw = SAMPLE / "work" / f"{name}-raw.tif"
    built = build_area(src, fixes, raw, on_strip)
    total = time.perf_counter() - started
    dest = SAMPLE / name / f"{RECIPE['sprout']['id']}.tif"
    cog_bytes = to_cog(raw, dest)
    sums = built["tallies"]
    tally_bytes = 0
    for i, year in enumerate(YEARS):
        column = ledger.pressure_column(year)
        tally_bytes += ledger.write_tally(sums[i].astype(np.float64), row0 // K, col0 // K, K, NAMES,
                                          SAMPLE / name / f"{column.id}-tally.tif", "float32")
    km2 = float(ledger.row_areas(row0, rows).sum() * cols)
    input_bytes = {key: Path(path).stat().st_size for key, (path, _band) in files.items()}
    by_year = {}
    for i, year in enumerate(YEARS):
        classes = {n: float(sums[i, j].sum(dtype=np.float64)) for j, n in enumerate(NAMES)}
        counted = sum(classes.values())
        by_year[year] = {
            "classes_km2": classes,
            "classes_sum_km2": counted,
            "valid_plus_pressure_on_nodata_km2": acc["valid_km2"] + float(acc["pressure_on_nodata_km2"][i]),
            "sums_agree": ledger.agrees(counted, acc["valid_km2"] + float(acc["pressure_on_nodata_km2"][i])),
            "pressure_on_nodata_km2": float(acc["pressure_on_nodata_km2"][i]),
            "class_le_layer": all(classes[n] <= acc["layer_km2"][year][n] + 1e-9 for n in acc["layer_km2"][year]),
        }
    result = {
        "window": name, "km2": km2, "valid_km2": acc["valid_km2"], "cells": [rows, cols],
        "seconds": round(total, 1), "parts": built["seconds"], "peak_memory_bytes": tallies.batch.peak_memory_bytes(),
        "cog_bytes": cog_bytes, "tally_bytes": tally_bytes,
        "input_bytes": sum(input_bytes.values()), "input_bytes_by_input": input_bytes,
        "reference_pixels": acc["reference_pixels"], "reference_differ": acc["reference_differ"][:20],
        "class_over_layer": acc["class_over_layer"][:20], "dated_before_year_counted": acc["dated_before_year_counted"],
        "dated_switches_km2": acc["dated_switches"], "overlaps_2024": acc["overlaps"],
        "layer_km2": acc["layer_km2"], "years": by_year,
    }
    out = SAMPLE / "results"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"window-{name}.json").write_text(json.dumps(result, indent=1) + "\n")
    return result


def command_check(name: str) -> dict:
    """The window sprout read back as each year's ledger column: its tally equals the one written in the same pass,
    and every window place's ledger count equals a direct full-resolution count."""
    window = next(w for w in ledger.WINDOWS if w.name == name)
    sprout = SAMPLE / name / f"{RECIPE['sprout']['id']}.tif"
    rows = json.loads((ledger.DATA / f"{name}-places.json").read_text())
    places = [(row, ledger.shape_of(row)) for row in rows]
    places = [(row, geom) for row, geom in places if geom is not None]
    covers = {row["boundary_id"]: ledger.cover(geom, K, window.bounds) for row, geom in places}
    out = {"window": name, "places": len(places), "tally_differ": 0, "failures": [], "worst_km2": 0.0}
    started = time.perf_counter()
    for i, year in enumerate(YEARS):
        column = ledger.pressure_column(year)
        vrt = SAMPLE / "work" / f"{name}-{year}.vrt"
        gdal.BuildVRT(str(vrt), [str(sprout)], bandList=[i + 1])
        reader = ledger.Reader(column, {"v": vrt})
        tallied = ledger.tally(reader, K)
        ds = gdal.Open(str(SAMPLE / name / f"{column.id}-tally.tif"))
        written = ds.ReadAsArray().astype(np.float64).reshape(tallied[0].shape)
        ds = None
        stored32 = tallied[0].astype(np.float32).astype(np.float64)
        out["tally_differ"] += int((written != stored32).sum())
        for row, geom in places:
            got, _pixels = ledger.ledger_count(reader, (written, tallied[1], tallied[2]), covers[row["boundary_id"]])
            want = ledger.direct_count(reader, geom, window.bounds)
            for j, band in enumerate(NAMES):
                diff = abs(float(got[j]) - float(want[j]))
                out["worst_km2"] = max(out["worst_km2"], diff)
                if not ledger.agrees(float(got[j]), float(want[j])):
                    out["failures"].append({"place": row["name"], "year": year, "class": band,
                                            "ledger": float(got[j]), "direct": float(want[j])})
    out["seconds"] = round(time.perf_counter() - started, 1)
    (SAMPLE / "results" / f"check-{name}.json").write_text(json.dumps(out, indent=1) + "\n")
    return out


# ---- Batch --------------------------------------------------------------------------

batch, gcs = tallies.batch, tallies.gcs
SCRATCH = f"gs://nature-watch-bucket/scratch/sprout/{RECIPE['sprout']['id']}/"
WORK = ROOT / "data" / "pressure"
PILOT = tallies.PILOT  # the tally pilot's five blocks hold the three windows
TASKS = 48
PARALLEL = 8  # 16 CPUs across all regions (CPUS_ALL_REGIONS) and 8 external addresses in europe-west1
SHAPE = {**batch.SHAPE, "machine": "n2-standard-2", "disk_gb": 30,
         "max_run_seconds": 3 * 3600, "max_retries": 1}  # densest task is about 2 h; bounds a runaway
GDAL_CACHE = 1536 * 2**20  # a 512-row tile row of every COG input, so a strip edge is not read twice
CODE_FILES = (
    "sprout/pressure.py", *tallies.CODE_FILES,
    "cookbook/recipes/pressure-2015-2025-v1.yaml", "cookbook/recipes/dams-2026-10-v4.yaml",
)


def sprout_object(block: str, suffix: str, pilot: bool) -> str:
    prefix = f"{SCRATCH}pilot/" if pilot else f"{RECIPE['sprout']['path']}blocks/"
    return f"{prefix}{block}.{suffix}"


def block_files(bounds, work: Path) -> dict:
    """A block-sized VRT of every input, band 1 of each. None where Hansen has no tile."""
    out = {}
    for name, source in inputs().items():
        path = tallies.input_vrt(source, bounds, work / f"{name}.vrt")
        out[name] = None if path is None else (path, 1)
    return out


def bytes_read() -> int:
    stats = json.loads(gdal.NetworkStatsGetAsSerializedJSON() or "{}")
    return int(stats.get("methods", {}).get("GET", {}).get("downloaded_bytes", 0))


def upload(local: Path, dest: str) -> None:
    tallies.upload(local, dest)
    local.unlink()


def build_block(block: str, fixes: Fixes, pilot: bool, work: Path) -> dict:
    started = time.perf_counter()
    gdal.NetworkStatsReset()
    bounds = tallies.block_bounds(block)
    west, _south, _east, north = bounds
    row0, col0 = ledger.pixel_row(north), ledger.pixel_col(west)
    size = ledger.to_px(tallies.BLOCK_DEG)
    src = Inputs(block_files(bounds, work), row0, col0, size, size)
    raw = work / f"{block}.raw.tif"
    built = build_area(src, fixes, raw)
    src = None
    sums = built["tallies"]
    t0 = time.perf_counter()
    cog_bytes = 0
    if sums.any():
        local = work / f"{block}.tif"
        cog_bytes = to_cog(raw, local)
        upload(local, sprout_object(block, "tif", pilot))
    else:
        raw.unlink()
    cog_seconds = time.perf_counter() - t0
    tally_bytes = 0
    for i, year in enumerate(YEARS):
        column = ledger.pressure_column(year)
        values = sums[i].astype(np.float64)
        n = 0
        if values.any():
            local = work / f"{column.id}-{block}.tif"
            n = ledger.write_tally(values, row0 // K, col0 // K, K, NAMES, local, tallies.DTYPE)
            upload(local, tallies.block_object(column.id, block, "tif", pilot))
        tally_bytes += n
        record = tallies.block_record(column, block, values, n, 0.0)
        gcs.vsi_write_text(gcs.gs_to_vsi(tallies.block_object(column.id, block, "json", pilot)), json.dumps(record, indent=1) + "\n")
    return {
        "block": block, "bytes": cog_bytes, "tally_bytes": tally_bytes,
        "width": size, "height": size, "transform": [west, ledger.PIXEL, 0, north, 0, -ledger.PIXEL],
        "km2": {name: float(sums[:, j].sum(dtype=np.float64) / len(YEARS)) for j, name in enumerate(NAMES)},
        "bytes_read": bytes_read(), "parts": {**built["seconds"], "cog": round(cog_seconds, 1)},
        "seconds": round(time.perf_counter() - started, 1), "peak_memory_bytes": batch.peak_memory_bytes(),
        "written": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def done(block: str, pilot: bool) -> bool:
    if not batch.is_complete(batch.read_record(sprout_object(block, "json", pilot)), sprout_object(block, "tif", pilot)):
        return False
    return all(batch.is_complete(batch.read_record(tallies.block_object(f"pressure-{y}-v1", block, "json", pilot)),
                                 tallies.block_object(f"pressure-{y}-v1", block, "tif", pilot)) for y in YEARS)


def run_task(plan: dict, work: Path) -> None:
    import os

    if os.environ.get(gcs.BATCH_ENV) != "1":
        raise SystemExit("This runs as a Batch task in europe-west1. From this computer: python sprout/pressure.py submit ...")
    work.mkdir(parents=True, exist_ok=True)
    gdal.SetCacheMax(GDAL_CACHE)
    gdal.SetConfigOption("CPL_VSIL_NETWORK_STATS_ENABLED", "YES")
    gdal.SetConfigOption("GDAL_HTTP_MAX_RETRY", "5")
    gdal.SetConfigOption("GDAL_HTTP_RETRY_DELAY", "2")
    fixes = load_fixes(lambda path: gcs.vsi_read_text(gcs.gs_to_vsi(path)))
    for block in plan["groups"][int(os.environ.get("BATCH_TASK_INDEX", "0"))]:
        if done(block, plan["pilot"]):
            print(f"skip {block}: already written", flush=True)
            continue
        record = build_block(block, fixes, plan["pilot"], work)
        gcs.vsi_write_text(gcs.gs_to_vsi(sprout_object(block, "json", plan["pilot"])), json.dumps(record, indent=1) + "\n")
        print(json.dumps(record), flush=True)


def plan_blocks() -> list[str]:
    """Every block an input reaches: the tally columns' blocks and the datamask's tiles."""
    columns = json.loads((tallies.WORK / "columns.json").read_text())  # tallies.py plan, 19 December 2026
    blocks = {b for names in columns.values() for b in names}
    seed = ledger.load(RECIPE["inputs"]["hansen"])["seed"]
    pattern = seed["path"] + seed["object"].format(layer="datamask", tile="*")
    for line in tallies.gcloud_text(["storage", "ls", pattern]).split():
        parts = line.rsplit("_", 2)
        blocks.add(tallies.hansen_block(f"{parts[-2]}_{parts[-1][:4]}"))
    return sorted(blocks)


def make_plan(pilot: bool) -> dict:
    code = tallies.subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, text=True, capture_output=True).stdout.strip()
    if pilot:
        return {"pilot": True, "groups": [list(PILOT)], "code": code}
    blocks = plan_blocks()
    return {"pilot": False, "groups": batch.groups(blocks, {b: 1.0 for b in blocks}, TASKS), "code": code}


def command_submit(pilot: bool, approved: bool, tasks: int | None = None) -> None:
    """Submit the plan's first `tasks` groups, or all of them; a later submit skips the blocks already written."""
    plan = make_plan(pilot)
    count = min(tasks or len(plan["groups"]), len(plan["groups"]))
    stamp = time.strftime("%Y%m%d%H%M", time.gmtime())
    name = f"sprout-{RECIPE['sprout']['id']}{'-pilot' if pilot else ''}-{stamp}"
    prefix = f"{SCRATCH}jobs/{name}/"
    config = batch.batch_job(prefix, count, "sprout/pressure.py", CODE_FILES, PARALLEL, SHAPE)
    install = (
        "apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-pip\n"
        "python3 -m pip install -q --break-system-packages -r /tmp/in/stats/requirements.txt -r /tmp/in/cookbook/requirements.txt\n"
    )
    command = "python3 /tmp/in/sprout/pressure.py run --plan /tmp/in/plan.json --work /tmp/work\n"
    container = config["taskGroups"][0]["taskSpec"]["runnables"][0]["container"]
    container["commands"] = ["-c", "set -eu\n" + batch.bootstrap(prefix, CODE_FILES) + install + command]
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "plan.json").write_text(json.dumps(plan) + "\n")
    (WORK / "recipe.json").write_text(json.dumps(RECIPE, default=str) + "\n")
    config_path = WORK / f"{name}.json"
    config_path.write_text(json.dumps(config, indent=2) + "\n")
    sizes = [len(g) for g in plan["groups"][:count]]
    print(f"job {name}: {len(sizes)} task(s), {sum(sizes)} blocks, spot {SHAPE['machine']}, {min(len(sizes), PARALLEL)} at a time, "
          f"code {plan['code'][:7]}")
    print(f"status: gcloud batch jobs describe {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"cancel: gcloud batch jobs delete {name} --location={gcs.REGION} --project={gcs.PROJECT}")
    print(f"output: {SCRATCH + 'pilot/' if pilot else RECIPE['sprout']['path'] + 'blocks/'} and the pressure-<year>-v1 tallies")
    if not approved:
        print("not submitted: pass --approved once the cost is approved")
        return
    for relative in CODE_FILES:
        gcs.upload_with_gcloud(ROOT / relative, prefix + "code/" + relative)
    for path in (WORK / "recipe.json", WORK / "plan.json"):
        gcs.upload_with_gcloud(path, prefix + "code/" + path.name)
    gcs.gcloud(["batch", "jobs", "submit", name, f"--location={gcs.REGION}", f"--config={config_path}"])
    print(f"submitted {name}", flush=True)


def fetch_records(pilot: bool) -> dict[str, dict]:
    prefix = f"{SCRATCH}pilot/" if pilot else f"{RECIPE['sprout']['path']}blocks/"
    return batch.fetch_records(prefix, WORK / "records" / ("pilot" if pilot else "full"))


def command_records(pilot: bool) -> dict:
    records = fetch_records(pilot)
    out = {"blocks": len(records), "with_data": sum(1 for r in records.values() if r["bytes"])}
    for key in ("bytes", "tally_bytes", "bytes_read", "seconds"):
        out[key] = round(sum(r[key] for r in records.values()), 1)
    out["parts"] = {k: round(sum(r["parts"][k] for r in records.values()), 1) for k in ("read", "classify", "write", "cog")}
    out["seconds_max"] = max((r["seconds"] for r in records.values()), default=0)
    out["peak_memory_bytes_max"] = max((r["peak_memory_bytes"] for r in records.values()), default=0)
    out["km2"] = {n: round(sum(r["km2"][n] for r in records.values()), 1) for n in NAMES}
    print(json.dumps(out, indent=1))
    return out


def command_pilotcheck() -> dict:
    """Each window cut from the pilot COGs and tallies against the laptop window of the sample."""
    ledger.authorize()
    gdal.SetConfigOption("GDAL_HTTP_MAX_RETRY", "5")
    out = {"windows": {}}
    for window in ledger.WINDOWS:
        paths = [gcs.gs_to_vsi(sprout_object(b, "tif", True)) for b in PILOT]
        ds = gdal.BuildVRT("", [p for p in paths if gdal.VSIStatL(p) is not None], outputBounds=window.bounds,
                           xRes=ledger.PIXEL, yRes=ledger.PIXEL)
        got = ds.ReadAsArray()
        ds = gdal.Open(str(SAMPLE / window.name / f"{RECIPE['sprout']['id']}.tif"))
        want = ds.ReadAsArray()
        ds = None
        row = {"pixels": int(want.size), "sprout_differ": int((got != want).sum()), "tally_differ": 0}
        for year in YEARS:
            column = ledger.pressure_column(year)
            paths = [gcs.gs_to_vsi(tallies.block_object(column.id, b, "tif", True)) for b in PILOT]
            cells = tallies.read_cells([p for p in paths if gdal.VSIStatL(p) is not None], window.bounds, len(NAMES))
            ds = gdal.Open(str(SAMPLE / window.name / f"{column.id}-tally.tif"))
            local = ds.ReadAsArray().astype(np.float64).reshape(cells.shape)
            ds = None
            row["tally_differ"] += int((~np.vectorize(ledger.agrees)(cells, local)).sum())
        out["windows"][window.name] = row
        print(window.name, json.dumps(row), flush=True)
    out["records"] = command_records(True)
    (WORK / "pilotcheck.json").write_text(json.dumps(out, indent=1) + "\n")
    return out

# ---- collect: the sprout VRT and STAC, each year's tally VRT and tally.json --------


def sprout_vrt_text(records: list[dict]) -> str:
    """One band a year over the global grid, from the blocks with a COG. Elsewhere reads nodata."""
    width, height = round(360 / ledger.PIXEL), round(180 / ledger.PIXEL)
    classes = gcs.xml_escape(json.dumps({str(CODE[n]): n for n in NAMES}))
    lines = [f'<VRTDataset rasterXSize="{width}" rasterYSize="{height}">',
             f'  <SRS dataAxisToSRSAxisMapping="2,1">{gcs.xml_escape(ledger.corrections.wgs84().ExportToWkt())}</SRS>',
             f"  <GeoTransform>{ledger.ORIGIN_X}, {ledger.PIXEL}, 0, {ledger.ORIGIN_Y}, 0, {-ledger.PIXEL}</GeoTransform>",
             f'  <Metadata>\n    <MDI key="version">{RECIPE["sprout"]["id"]}</MDI>\n    <MDI key="classes">{classes}</MDI>\n  </Metadata>']
    for index, year in enumerate(YEARS, start=1):
        lines += [f'  <VRTRasterBand dataType="Byte" band="{index}">', f"    <Description>{year}</Description>",
                  f"    <NoDataValue>{NODATA}</NoDataValue>"]
        for r in records:
            x = round((r["transform"][0] - ledger.ORIGIN_X) / ledger.PIXEL)
            y = round((ledger.ORIGIN_Y - r["transform"][3]) / ledger.PIXEL)
            lines += ["    <ComplexSource>",
                      f'      <SourceFilename relativeToVRT="1">blocks/{r["block"]}.tif</SourceFilename>',
                      f"      <SourceBand>{index}</SourceBand>",
                      f'      <SrcRect xOff="0" yOff="0" xSize="{r["width"]}" ySize="{r["height"]}"/>',
                      f'      <DstRect xOff="{x}" yOff="{y}" xSize="{r["width"]}" ySize="{r["height"]}"/>',
                      f"      <NODATA>{NODATA}</NODATA>",
                      "    </ComplexSource>"]
        lines.append("  </VRTRasterBand>")
    lines.append("</VRTDataset>")
    return "\n".join(lines) + "\n"


def stac_documents(records: list[dict]) -> tuple[dict, dict]:
    sprout = RECIPE["sprout"]
    start, end = f"{FIRST}-01-01T00:00:00Z", f"{LAST}-12-31T23:59:59Z"
    bbox = [-180.0, -90.0, 180.0, 90.0]
    item_name = f"{sprout['id']}.json"
    links = [{"rel": "root", "href": "./collection.json", "type": "application/json"}]
    description = (f"Generated from cookbook/recipes/{RECIPE['id']}.yaml: the dominant pressure on each pixel in each year, "
                   f"one band a year, {FIRST} to {LAST}. The lowest class code present wins.")
    collection = {
        "stac_version": "1.0.0", "type": "Collection", "id": sprout["id"], "title": RECIPE["title"],
        "description": description, "license": "various",
        "extent": {"spatial": {"bbox": [bbox]}, "temporal": {"interval": [[start, end]]}},
        "links": [*links, {"rel": "self", "href": "./collection.json", "type": "application/json"},
                  {"rel": "item", "href": f"./{item_name}", "type": "application/json"}],
    }
    classes = [{"value": CODE[n], "name": n} for n in NAMES]
    item = {
        "stac_version": "1.0.0", "type": "Feature",
        "stac_extensions": ["https://stac-extensions.github.io/raster/v1.1.0/schema.json",
                            "https://stac-extensions.github.io/classification/v1.1.0/schema.json"],
        "id": sprout["id"], "collection": sprout["id"], "bbox": bbox,
        "geometry": {"type": "Polygon", "coordinates": [[[-180, -90], [180, -90], [180, 90], [-180, 90], [-180, -90]]]},
        "properties": {"datetime": None, "start_datetime": start, "end_datetime": end, "title": RECIPE["title"]},
        "assets": {
            "data": {
                "href": gcs.gs_join(sprout["path"], sprout["vrt"]), "type": gcs.VRT_TYPE, "roles": ["data"], "title": RECIPE["title"],
                "raster:bands": [{"name": str(year), "data_type": "uint8", "nodata": NODATA,
                                  "spatial_resolution": float(RECIPE["grid"]["pixel_size_deg"]),
                                  "classification:classes": classes} for year in YEARS],
            },
            **{f"block-{r['block']}": {"href": sprout_object(r["block"], "tif", False), "type": gcs.COG_TYPE, "roles": ["data"]}
               for r in records if r["bytes"]},
        },
        "links": [*links, {"rel": "collection", "href": "./collection.json", "type": "application/json"},
                  {"rel": "self", "href": f"./{item_name}", "type": "application/json"}],
    }
    return collection, item


def command_collect() -> None:
    plan = json.loads((WORK / "plan.json").read_text())
    if plan["pilot"]:
        raise SystemExit("the last plan was a pilot")
    blocks = [b for g in plan["groups"] for b in g]
    records = fetch_records(False)
    missing = [b for b in blocks if b not in records]
    if missing:
        raise SystemExit(f"{len(missing)} blocks have no record, for example {missing[0]}")
    with_data = [records[b] for b in blocks if records[b]["bytes"]]
    out = WORK / "collect" / RECIPE["sprout"]["id"]
    out.mkdir(parents=True, exist_ok=True)
    (out / RECIPE["sprout"]["vrt"]).write_text(sprout_vrt_text(with_data))
    collection, item = stac_documents(with_data)
    (out / "collection.json").write_text(json.dumps(collection, indent=2) + "\n")
    (out / f"{RECIPE['sprout']['id']}.json").write_text(json.dumps(item, indent=2) + "\n")
    for path in sorted(out.iterdir()):
        gcs.upload_with_gcloud(path, gcs.gs_join(RECIPE["sprout"]["path"], path.name))
    print(f"{RECIPE['sprout']['vrt']}: {len(with_data)} of {len(blocks)} blocks with data", flush=True)
    for year in YEARS:
        column = ledger.pressure_column(year)
        prefix = tallies.column_prefix(column.id, False)
        found = batch.fetch_records(gcs.gs_join(prefix, "blocks/"), WORK / "records" / "tallies" / column.id)
        missing = [b for b in blocks if b not in found]
        if missing:
            raise SystemExit(f"{column.id}: {len(missing)} blocks have no record, for example {missing[0]}")
        here = sorted(b for b in blocks if found[b]["bytes"])
        body = tallies.manifest(column, blocks, found, plan["code"], None)
        body["bands"] = [{"name": n, "sums": f"km2 of pixels whose dominant pressure in {year} is {n}"} for n in NAMES]
        body["sprout"] = gcs.gs_join(RECIPE["sprout"]["path"], RECIPE["sprout"]["vrt"])
        folder = WORK / "collect" / column.id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{column.id}.vrt").write_text(tallies.tally_vrt_text(column, here))
        (folder / "tally.json").write_text(json.dumps(body, indent=1) + "\n")
        for path in sorted(folder.iterdir()):
            gcs.upload_with_gcloud(path, prefix + path.name)
        print(f"{column.id}: {len(here)} of {len(blocks)} blocks with data, {body['bytes']:,} bytes", flush=True)


def command_fullcheck() -> dict:
    """Each window read through the published VRTs against the laptop window of the sample."""
    ledger.authorize()
    gdal.SetConfigOption("GDAL_HTTP_MAX_RETRY", "5")
    vrt = gcs.gs_to_vsi(gcs.gs_join(RECIPE["sprout"]["path"], RECIPE["sprout"]["vrt"]))
    out = {"windows": {}}
    for window in ledger.WINDOWS:
        ds = gdal.BuildVRT("", [vrt], outputBounds=window.bounds, xRes=ledger.PIXEL, yRes=ledger.PIXEL)
        got = ds.ReadAsArray()
        ds = gdal.Open(str(SAMPLE / window.name / f"{RECIPE['sprout']['id']}.tif"))
        want = ds.ReadAsArray()
        ds = None
        row = {"pixels": int(want.size), "sprout_differ": int((got != want).sum()), "tally_differ": 0}
        for year in YEARS:
            column = ledger.pressure_column(year)
            path = gcs.gs_to_vsi(tallies.column_prefix(column.id, False) + f"{column.id}.vrt")
            cells = tallies.read_cells([path], window.bounds, len(NAMES))
            ds = gdal.Open(str(SAMPLE / window.name / f"{column.id}-tally.tif"))
            local = ds.ReadAsArray().astype(np.float64).reshape(cells.shape)
            ds = None
            row["tally_differ"] += int((~np.vectorize(ledger.agrees)(cells, local)).sum())
        out["windows"][window.name] = row
        print(window.name, json.dumps(row), flush=True)
    (WORK / "fullcheck.json").write_text(json.dumps(out, indent=1) + "\n")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("window", "check", "submit", "run", "records", "pilotcheck", "collect", "fullcheck"))
    parser.add_argument("names", nargs="*")
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--approved", action="store_true")
    parser.add_argument("--tasks", type=int, help="submit only the first N tasks of the plan")
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--work", type=Path, default=Path("/tmp/work"))
    parser.add_argument("--recipe", type=Path)  # passed by the shared job layout; the recipe is read from cookbook/
    args = parser.parse_args()
    if args.command == "submit":
        return command_submit(args.pilot, args.approved, args.tasks)
    if args.command == "run":
        return run_task(json.loads(args.plan.read_text()), args.work)
    if args.command == "records":
        return command_records(args.pilot) and None
    if args.command == "pilotcheck":
        return command_pilotcheck() and None
    if args.command == "collect":
        return command_collect()
    if args.command == "fullcheck":
        return command_fullcheck() and None
    for name in args.names:
        if args.command == "window":
            result = command_window(name)
            brief = {k: result[k] for k in ("window", "km2", "seconds", "parts", "cog_bytes", "tally_bytes", "input_bytes",
                                            "reference_pixels", "dated_before_year_counted", "peak_memory_bytes")}
            brief["reference_differ"] = len(result["reference_differ"])
            brief["class_over_layer"] = len(result["class_over_layer"])
            brief["sums_agree"] = all(y["sums_agree"] for y in result["years"].values())
            brief["class_le_layer"] = all(y["class_le_layer"] for y in result["years"].values())
            print(json.dumps(brief), flush=True)
        else:
            result = command_check(name)
            print(json.dumps({k: (len(v) if k == "failures" else v) for k, v in result.items()}), flush=True)


if __name__ == "__main__":
    main()
