"""Which rail segments the railways sprout keeps, and the status each part burns, from the recipe's `rail` block.

Status: 3 working, 2 disused, 1 abandoned, the highest winning in a cell.
"""
from __future__ import annotations

import json
from pathlib import Path

RECIPE_PATH = Path(__file__).resolve().parents[1] / "cookbook" / "recipes" / "railways-2026-10-v1.yaml"


def load_recipe(path: Path) -> dict:
    """The recipe YAML, or the JSON copy beside it that a Batch task gets, since its container has no PyYAML."""
    copy = path.with_suffix(".json")
    if copy.exists():
        return json.loads(copy.read_text())
    import yaml

    return yaml.safe_load(path.read_text())


RECIPE = load_recipe(RECIPE_PATH)
RAIL = RECIPE["rail"]

MAIN_LINE = tuple(RAIL["classes"])
UNKNOWN_KEPT_WITH = set(RAIL["unknown_kept_with"])
LEFT_OUT = set(RAIL["left_out"])
STATUS_NAMES = {int(v): s["name"] for v, s in RAIL["status"].items()}
STATUS_FLAGS = {s["flag"]: int(v) for v, s in RAIL["status"].items() if "flag" in s}  # is_disused 2, is_abandoned 1
WORKING = max(STATUS_NAMES)
DISUSED = STATUS_FLAGS["is_disused"]
ABANDONED = STATUS_FLAGS["is_abandoned"]


def flags(rail_flags) -> set[str]:
    """Every rail flag on a segment, whatever part of it the flag covers."""
    out: set[str] = set()
    for f in rail_flags or []:
        out.update(f.get("values") or [])
    return out


def kept(cls: str | None, rail_flags) -> bool:
    return cls in MAIN_LINE or (cls == "unknown" and bool(flags(rail_flags) & UNKNOWN_KEPT_WITH))


def status(cls: str | None, rail_flags) -> int:
    """0 when the segment is not kept, otherwise the lowest status any flag gives it (for a whole-segment look)."""
    if not kept(cls, rail_flags):
        return 0
    return min([STATUS_FLAGS[f] for f in flags(rail_flags) if f in STATUS_FLAGS] or [WORKING])


def pieces(cls: str | None, rail_flags) -> list[tuple[float, float, int]]:
    """The parts of a kept segment the sprout burns: (from, to, status), as fractions of its length.

    A flag with `between` covers only that part; one without covers the whole segment. Parts under a LEFT_OUT flag
    (tunnels) are not burned. Where flags overlap, the lowest status wins: abandoned over disused.
    An `unknown` segment burns only its parts under one of UNKNOWN_KEPT_WITH.
    """
    if not kept(cls, rail_flags):
        return []
    spans: dict[str, list[tuple[float, float]]] = {}
    for f in rail_flags or []:
        between = f.get("between") or [0.0, 1.0]
        for value in f.get("values") or []:
            spans.setdefault(value, []).append((float(between[0]), float(between[1])))
    cuts = sorted({0.0, 1.0, *(x for s in spans.values() for span in s for x in span)})

    def covered(flag: str, a: float, b: float) -> bool:
        return any(lo <= a and b <= hi for lo, hi in spans.get(flag, []))

    out: list[tuple[float, float, int]] = []
    for a, b in zip(cuts, cuts[1:]):
        if b <= a or any(covered(f, a, b) for f in LEFT_OUT):
            continue
        if cls == "unknown" and not any(covered(f, a, b) for f in UNKNOWN_KEPT_WITH):
            continue
        value = min([v for f, v in STATUS_FLAGS.items() if covered(f, a, b)] or [WORKING])
        if out and out[-1][1] == a and out[-1][2] == value:
            out[-1] = (out[-1][0], b, value)
        else:
            out.append((a, b, value))
    return out
