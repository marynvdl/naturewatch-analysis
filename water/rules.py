"""The Water rules, read from the two recipes, as DuckDB SQL for the sprouts and tiles and in Python for the tests.

dams         Global Dam Watch dams and reservoirs, every OpenStreetMap dam, and every OpenStreetMap reservoir that
             does not meet a Global Dam Watch reservoir.
water-works  canals, weirs, water pipelines and wastewater ponds from OpenStreetMap.
The recipes are the catalog: cookbook/recipes/dams-2026-10-v1.yaml and water-works-2026-10-v1.yaml.
"""
from __future__ import annotations

import json
from pathlib import Path

RECIPES = Path(__file__).resolve().parents[1] / "cookbook" / "recipes"
DAMS_RECIPE = RECIPES / "dams-2026-10-v1.yaml"
WORKS_RECIPE = RECIPES / "water-works-2026-10-v1.yaml"


def load_recipe(path: Path) -> dict:
    """The recipe YAML, or the JSON copy beside it that a Batch task gets, since its container has no PyYAML."""
    copy = path.with_suffix(".json")
    if copy.exists():
        return json.loads(copy.read_text())
    import yaml

    return yaml.safe_load(path.read_text())


DAMS = load_recipe(DAMS_RECIPE)
WORKS = load_recipe(WORKS_RECIPE)
_dams = DAMS["dams"]
_works = WORKS["works"]
NULL = DAMS["sources"]["gdw"]["null_number"]
MATCH_DEG = _dams["match_deg"]
GDW_CARD = dict(_dams["gdw_card"])
OSM_CARD = dict(_dams["osm_card"])
WORKS_CARD = dict(_works["card"])
DAM_VALUES = {name: int(v) for v, name in DAMS["sprout"]["bands"]["kind"].items() if int(v) > 0}
WORK_VALUES = {name: int(v) for v, name in WORKS["sprout"]["bands"]["kind"].items() if int(v) > 0}
KINDS = dict(_works["kinds"])
SUBSTANCES = set(KINDS["pipeline"]["substance"])

# The card columns every dams row carries, from either source. Numbers from Global Dam Watch, names from both.
DAM_COLUMNS = ["kind", "source", "gdw_id", "name", "alt_name", "reservoir", "river", "country", "year", "height_m",
               "length_m", "area_km2", "capacity_mcm", "power_mw", "main_use", "operator", "start_date", "osm_id"]
WORK_COLUMNS = ["kind", *WORKS_CARD]


def quoted(values) -> str:
    return ", ".join("'" + str(v).replace("'", "''") + "'" for v in values)


def gdw_value(column: str) -> str:
    """A Global Dam Watch value with its missing markers (-99, an empty string) as NULL."""
    return f"nullif(nullif(CAST({column} AS VARCHAR), '{NULL}'), '')"


def gdw_number(column: str) -> str:
    return f"CASE WHEN {column} = {NULL} THEN NULL ELSE {column} END"


def is_kept_pipeline(tags: dict | None) -> bool:
    """A water pipeline, buried or not. An untagged pipeline may carry oil or gas, so it is left out."""
    return (tags or {}).get("substance") in SUBSTANCES


def dams_query(infra: str, water: str, gdw_dams: str, gdw_reservoirs: str, gdw_match: str | None = None,
               match: bool = True, home: bool = False) -> str:
    """Every kept dam and reservoir with its kind, source, value, card and geometry. Sources are table expressions.

    An OpenStreetMap dam near a Global Dam Watch dam is kept as a line, without a card of its own (it has gdw_id),
    and lends its name to that dam's card. `match=False` skips that match, which only the cards need.
    An OpenStreetMap reservoir is dropped when it meets a reservoir of `gdw_match` (by default `gdw_reservoirs`):
    a Batch block passes every Global Dam Watch reservoir its OpenStreetMap reservoirs reach, not only its own.
    With `home`, every source has a boolean `home` column and every row carries it: the tiles job writes a feature
    only from the block it belongs to, while reading the neighbours for the dam match.
    """
    h = ", home" if home else ""
    osm_dams = _dams["osm_dams"]
    osm_res = _dams["osm_reservoirs"]
    g = GDW_CARD
    gdw_cols = lambda: (  # noqa: E731
        f"{g['gdw_id']} AS gdw_id, {gdw_value(g['reservoir'])} AS reservoir, {gdw_value(g['river'])} AS river, "
        f"{gdw_value(g['country'])} AS country, {gdw_number(g['year'])} AS year, {gdw_number(g['height_m'])} AS height_m, "
        f"{gdw_number(g['length_m'])} AS length_m, round({gdw_number(g['area_km2'])}, 3) AS area_km2, "
        f"round({gdw_number(g['capacity_mcm'])}, 3) AS capacity_mcm, {gdw_number(g['power_mw'])} AS power_mw, "
        f"{gdw_value(g['main_use'])} AS main_use, NULL AS operator, NULL AS start_date"
    )
    o = OSM_CARD
    osm_cols = (
        f"NULL AS reservoir, NULL AS river, NULL AS country, NULL::INTEGER AS year, "
        f"NULL::INTEGER AS height_m, NULL::INTEGER AS length_m, "
        f"round(CASE WHEN ST_GeometryType(geometry)::VARCHAR LIKE '%POLYGON' THEN ST_Area_Spheroid(geometry) / 1e6 END, 3) AS area_km2, "
        f"NULL::DOUBLE AS capacity_mcm, NULL::DOUBLE AS power_mw, NULL AS main_use, "
        f"{o['operator']} AS operator, {o['start_date']} AS start_date"
    )
    return f"""
        WITH gd AS (SELECT * FROM {gdw_dams}),
        gr AS (SELECT * FROM {gdw_reservoirs}),
        od AS (
            SELECT {o['name']} AS name, osm_id, source_tags, geometry{h} FROM {infra}
            WHERE subtype = '{osm_dams['subtype']}' AND class IN ({quoted(osm_dams['classes'])})
        ),
        od_match AS ({f"""
            SELECT od.*, (SELECT gd.{g['gdw_id']} FROM gd WHERE ST_DWithin(gd.geometry, od.geometry, {MATCH_DEG})
                          ORDER BY ST_Distance(gd.geometry, od.geometry) LIMIT 1) AS matched
            FROM od""" if match else "SELECT od.*, NULL::INTEGER AS matched FROM od"}
        ),
        ow AS (
            SELECT row_number() OVER () AS ow_row, * FROM {water} WHERE subtype = '{osm_res['subtype']}' AND class IN ({quoted(osm_res['classes'])})
        ),
        ow_met AS (
            SELECT DISTINCT ow.ow_row FROM ow JOIN {gdw_match or gdw_reservoirs} gm ON ST_Intersects(gm.geometry, ow.geometry)
        ),
        osm_name AS (
            SELECT matched, min(name) AS name FROM od_match WHERE matched IS NOT NULL AND name IS NOT NULL GROUP BY 1
        )
        SELECT 'dam' AS kind, 'gdw' AS source, coalesce(n.name, {gdw_value(g['name'])}, {gdw_value(g['reservoir'])}) AS name,
               CASE WHEN n.name IS NOT NULL THEN {gdw_value(g['name'])} END AS alt_name, {gdw_cols()},
               NULL AS osm_id, gd.geometry{', gd.home' if home else ''}
        FROM gd LEFT JOIN osm_name n ON n.matched = gd.{g['gdw_id']}
        UNION ALL BY NAME
        SELECT 'reservoir' AS kind, 'gdw' AS source, coalesce({gdw_value(g['reservoir'])}, {gdw_value(g['name'])}) AS name,
               NULL AS alt_name, {gdw_cols()}, NULL AS osm_id, geometry{h}
        FROM gr
        UNION ALL BY NAME
        SELECT 'dam' AS kind, 'osm' AS source, name, NULL AS alt_name, {osm_cols}, osm_id, geometry, matched AS gdw_id{h}
        FROM od_match
        UNION ALL BY NAME
        SELECT 'reservoir' AS kind, 'osm' AS source, {o['name']} AS name, NULL AS alt_name, {osm_cols}, NULL::INTEGER AS gdw_id, osm_id, geometry{h}
        FROM ow WHERE ow_row NOT IN (SELECT ow_row FROM ow_met)
    """


def works_query(infra: str, water: str, home: bool = False) -> str:
    """Every kept water work with its kind, card and geometry, and `home` from the sources when asked (see dams_query)."""
    h = ", home" if home else ""
    card = ", ".join(f"{sql} AS {key}" for key, sql in WORKS_CARD.items())
    parts = []
    for kind, rule in KINDS.items():
        source = water if rule["theme"] == "water" else infra
        subtypes = rule.get("subtypes", [rule.get("subtype")])
        where = f"subtype IN ({quoted(s for s in subtypes if s)})"
        if kind == "wastewater":
            where = f"({where} OR class IN ({quoted(rule['classes'])}))"
        else:
            where += f" AND class IN ({quoted(rule['classes'])})"
        if "substance" in rule:
            where += f" AND source_tags['substance'] IN ({quoted(rule['substance'])})"
        parts.append(f"SELECT '{kind}' AS kind, {card}, geometry{h} FROM {source} WHERE {where}")
    return "\nUNION ALL\n".join(parts)


def value_sql(values: dict[str, int]) -> str:
    return "CASE kind " + " ".join(f"WHEN '{k}' THEN {v}" for k, v in values.items()) + " END"


def water_seed_where() -> str:
    """The Overture base/water rows either sprout reads: reservoirs and basins, canals and wastewater."""
    res = _dams["osm_reservoirs"]
    parts = [f"(subtype = '{res['subtype']}' AND class IN ({quoted(res['classes'])}))"]
    for kind, rule in KINDS.items():
        if rule["theme"] != "water":
            continue
        subtypes = [s for s in rule.get("subtypes", [rule.get("subtype")]) if s]
        if kind == "wastewater":
            parts.append(f"(subtype IN ({quoted(subtypes)}) OR class IN ({quoted(rule['classes'])}))")
        else:
            parts.append(f"(subtype IN ({quoted(subtypes)}) AND class IN ({quoted(rule['classes'])}))")
    return "(" + " OR ".join(parts) + ")"
