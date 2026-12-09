"""The Oil and Gas rules, read from the two recipes, as DuckDB SQL for the seed and sprouts and in Python for the tests.

pipelines   Global Energy Monitor, OGIM and OpenStreetMap lines, merged with the best route winning.
sites       OGIM wells, facilities and flares, and Global Energy Monitor LNG terminals.
The recipes are the catalog: cookbook/recipes/pipelines-2026-10-v1.yaml and oil-gas-sites-2026-10-v1.yaml.
"""
from __future__ import annotations

import json
from pathlib import Path

RECIPES = Path(__file__).resolve().parents[1] / "cookbook" / "recipes"
PIPES_RECIPE = RECIPES / "pipelines-2026-10-v1.yaml"
SITES_RECIPE = RECIPES / "oil-gas-sites-2026-10-v1.yaml"


def load_recipe(path: Path) -> dict:
    """The recipe YAML, or the JSON copy beside it that a Batch task gets, since its container has no PyYAML."""
    copy = path.with_suffix(".json")
    if copy.exists():
        return json.loads(copy.read_text())
    import yaml

    return yaml.safe_load(path.read_text())


PIPES = load_recipe(PIPES_RECIPE)
SITES = load_recipe(SITES_RECIPE)
_pipes = PIPES["pipelines"]
_sites = SITES["sites"]

STATUS = _pipes["status"]
OGIM_EXCLUDE = tuple(_pipes["ogim"]["exclude_words"])
OSM_TAGS = tuple(_pipes["osm"]["tags"])
OSM_OIL_GAS = tuple(_pipes["osm"]["oil_gas"])
UNTAGGED_WITHIN_M = _pipes["osm"]["untagged_within_m"]
MERGE = _pipes["merge"]
MERGE_M = MERGE["merge_m"]
RANK = tuple(MERGE["rank"])
GEM_ACCURATE = tuple(MERGE["gem_accurate"])
MATCH_SHARE = MERGE["match_share"]
MIN_PART_M = MERGE["min_part_m"]
SEGMENT_M = MERGE["segment_m"]
MAX_ANGLE_DEG = MERGE["max_angle_deg"]
PIPE_BITS = {source: int(bit) for bit, source in PIPES["sprout"]["bands"]["sources"].items()}
SINCE_OFFSET = PIPES["sprout"]["bands"]["since"]["offset"]
FIRST_YEAR = _pipes["since"]["first_year"]
LAST_YEAR = _pipes["since"]["last_year"]

SITE_KINDS = dict(_sites["kinds"])  # kind -> OGIM layer, in the order that wins a cell
SITE_CODES = {kind: int(code) for code, kind in SITES["sprout"]["bands"]["kind"].items() if kind != "none"}
LNG = _sites["gem_lng"]
LNG_REPLACE_M = LNG["replace_m"]
FLARE_YEARS = tuple(range(2012, 2026))
TILES = PIPES["tiles"]


def quoted(values) -> str:
    return ", ".join("'" + str(v).replace("'", "''") + "'" for v in values)


def status_case(column: str, mapping: dict) -> str:
    """A CASE that maps the source's status to the recipe's, NULL when it is left out."""
    cases = " ".join(f"WHEN {column} = '{k}' THEN '{v}'" for k, v in mapping.items())
    return f"CASE {cases} END"


def gem_status(column: str = "Status", rules: dict | None = None) -> tuple[str, str]:
    """(status, proposed) SQL for a GEM row."""
    rules = rules or STATUS["gem"]
    both = {**rules["built"], **rules["proposed"]}
    return status_case(column, both), f"{column} IN ({quoted(rules['proposed'])})"


def ogim_status(column: str = "OGIM_STATUS") -> tuple[str, str]:
    rules = STATUS["ogim"]
    both = {**rules["built"], **rules["proposed"]}
    return status_case(column, both), f"{column} IN ({quoted(rules['proposed'])})"


def ogim_line_kept(fac_type: str = "FAC_TYPE", commodity: str = "COMMODITY") -> str:
    """An OGIM line is kept unless its type or commodity names one of the excluded words."""
    words = " OR ".join(f"upper(coalesce({c}, '')) LIKE '%{w}%'" for w in OGIM_EXCLUDE for c in (fac_type, commodity))
    return f"NOT ({words})"


def is_excluded_ogim(fac_type: str | None, commodity: str | None) -> bool:
    text = f"{fac_type or ''} {commodity or ''}".upper()
    return any(w in text for w in OGIM_EXCLUDE)


def osm_substance(tags: str = "source_tags") -> str:
    """The first of substance, content and produce, lower-cased; '' when none is set."""
    return "lower(coalesce(" + ", ".join(f"{tags}['{t}']" for t in OSM_TAGS) + ", ''))"


def osm_kind(tags: dict | None) -> str:
    """'oil_gas', 'untagged' or 'other' for a pipeline's OpenStreetMap tags."""
    tags = tags or {}
    value = next((tags[t] for t in OSM_TAGS if tags.get(t)), "").lower()
    if not value:
        return "untagged"
    return "oil_gas" if value in OSM_OIL_GAS else "other"


def year_sql(expr: str) -> str:
    """A year between FIRST_YEAR and LAST_YEAR from a value that starts with one, else NULL. OGIM's 1900-01-01 is its
    unknown date, so 1900 counts as none."""
    year = f"TRY_CAST(substr(CAST({expr} AS VARCHAR), 1, 4) AS INTEGER)"
    return f"CASE WHEN {year} > {FIRST_YEAR} AND {year} <= {LAST_YEAR} THEN {year} END"


def flare_since_sql() -> str:
    """A flare's first year with flared volume."""
    cases = " ".join(f"WHEN coalesce(MMCF_{y}, 0) > 0 THEN {y}" for y in FLARE_YEARS)
    return f"CASE {cases} END"


def angle_apart(a: float, b: float) -> float:
    """Degrees between two undirected line bearings, 0 to 90."""
    d = abs(a - b) % 180
    return min(d, 180 - d)


def gem_rank(accuracy: str | None) -> str:
    return "gem_accurate" if accuracy in GEM_ACCURATE else "gem"
