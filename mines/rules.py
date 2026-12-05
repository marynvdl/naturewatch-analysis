"""The rules of the Mines recipe, read from cookbook/recipes/mines-2026-10-v1.yaml: which Overture land-use rows are
kept and in what group, the year rule, and the sprout bits.
"""
from __future__ import annotations

import json
from pathlib import Path

RECIPE_PATH = Path(__file__).resolve().parent.parent / "cookbook" / "recipes" / "mines-2026-10-v1.yaml"


def _load(path: Path) -> dict:
    """The recipe, or the JSON copy a Batch task is given, since its image has no PyYAML."""
    copy = path.with_suffix(".json")
    if copy.exists():
        return json.loads(copy.read_text())
    import yaml

    return yaml.safe_load(path.read_text())


RECIPE = _load(RECIPE_PATH)
_osm = RECIPE["mines"]["osm"]
_since = RECIPE["mines"]["since"]

OSM_CLASSES = tuple(_osm["classes"])
OSM_GROUPS = ("quarry",) + tuple(_osm["groups"])  # quarry, ash, mine_waste, landfill
ONSET_SHARE = _since["onset_share"]
PERIODS = list(_since["periods"].items()) + [(str(y), y) for y in range(_since["first_year"], _since["last_year"] + 1)]
SINCE_OFFSET = RECIPE["sprout"]["bands"]["since"]["offset"]
# (source, kind) -> bit; kind None for a satellite source.
BITS = {}
for bit, label in RECIPE["sprout"]["bands"]["sources"].items():
    source, _, kind = label.partition(" ")
    BITS[(source, kind or None)] = int(bit)
CARD = tuple(RECIPE["mines"]["card"])
TILES = RECIPE["tiles"]


def _quoted(values) -> str:
    return ", ".join("'" + v.replace("'", "''") + "'" for v in values)


def _any_like(column: str, words) -> str:
    return " OR ".join(f"{column} LIKE '%{w}%'" for w in words) or "false"


def osm_group_sql() -> str:
    """A landfill's group from landfill:waste, then its name, in the recipe's order; a quarry is a quarry."""
    waste = "lower(coalesce(source_tags['landfill:waste'], ''))"
    name = "lower(coalesce(name, '')) || ' '"
    cases = ["WHEN class = 'quarry' THEN 'quarry'"]
    for group, rule in _osm["groups"].items():
        if not rule:
            continue
        cases.append(f"WHEN {waste} IN ({_quoted(rule['tags'])}) OR {_any_like(name, rule['words'])} THEN '{group}'")
    return f"CASE {' '.join(cases)} ELSE 'landfill' END"


def osm_query(landuse: str) -> str:
    """The kept polygons of a land-use read, with their group."""
    return f"""
        SELECT id, osm_id, class, name, source_tags, geometry, {osm_group_sql()} AS osm_group
        FROM {landuse}
        WHERE class IN ({_quoted(OSM_CLASSES)}) AND ST_GeometryType(geometry)::VARCHAR LIKE '%POLYGON'
    """


def since_sql() -> str:
    """A Xu polygon's year: the first period whose running total of damaged area reaches ONSET_SHARE of its total.
    NULL where it has no damaged area."""
    total = " + ".join(f"damage_area_km2_{p}" for p, _ in PERIODS)
    cases, running = [], []
    for period, year in PERIODS:
        running.append(f"damage_area_km2_{period}")
        cases.append(f"WHEN {' + '.join(running)} >= {ONSET_SHARE} * ({total}) THEN {year}")
    return f"CASE WHEN ({total}) = 0 THEN NULL {' '.join(cases)} END"
