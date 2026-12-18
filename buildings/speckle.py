"""Google's speckle rule for the Buildings sprout, on numpy arrays only.

The tiles (buildings/tiles.py) and sprout v2 (sprout/buildings_v2.py) both import it, so the rule has
one copy. It imports nothing from this repo: the sprout and tiles steps each have a module named cropland.
"""
from __future__ import annotations

import numpy as np

SOURCE_GOOGLE = 1
SHARE_SCALE = 250
SHARE_NODATA = 255
SEED_RADIUS = 72  # sprout cells, about 2 km: the sprout's TEMPO seed rule radius


def speckle_rule(share: np.ndarray, source: np.ndarray, floor: float = 0.0, seed: float = 0.0,
                 radius: int = SEED_RADIUS) -> np.ndarray:
    """Sprout share values (uint8, nodata 255) with Google's speckle set to 0. On Google cells only: a value
    below floor × 250 is 0, and with a seed, a cell is 0 unless a Google cell within radius cells reaches it.
    Cells outside the arrays are not seeds."""
    google = (source == SOURCE_GOOGLE) & (share != SHARE_NODATA)
    out = share.copy()
    if floor > 0:
        out[google & (share < floor * SHARE_SCALE)] = 0
    if seed > 0:
        near = dilate(google & (share >= seed * SHARE_SCALE), radius)
        out[google & ~near] = 0
    return out


def dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    """True where a True cell lies within `radius` cells either side, in a square window, by running sums.
    Cells outside the array count as False. The same as sprout/buildings.py dilate, without scipy."""
    out = mask.astype(np.int32)
    for axis in (0, 1):
        pad = [(0, 0), (0, 0)]
        pad[axis] = (radius + 1, radius)
        c = np.cumsum(np.pad(out, pad), axis=axis, dtype=np.int32)
        n = out.shape[axis]
        hi = np.take(c, np.arange(2 * radius + 1, 2 * radius + 1 + n), axis=axis)
        lo = np.take(c, np.arange(0, n), axis=axis)
        out = (hi - lo > 0).astype(np.int32)
    return out.astype(bool)
