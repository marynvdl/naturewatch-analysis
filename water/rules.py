"""The Water rules, read from the two recipes, as DuckDB SQL for the sprouts and tiles and in Python for the tests.

dams         Global Dam Watch dams and reservoirs, every OpenStreetMap dam, and every OpenStreetMap reservoir that
             does not meet a Global Dam Watch reservoir. A water polygon, pond or lake an OpenStreetMap dam touches
             is a reservoir too.
water-works  canals, weirs, water pipelines and wastewater ponds from OpenStreetMap.
The recipes are the catalog: cookbook/recipes/dams-2026-10-v2.yaml and water-works-2026-10-v1.yaml.
Version 1 of dams (dams-2026-10-v1.yaml) is published and kept; this code builds version 2.
"""
from __future__ import annotations

import json
from pathlib import Path

RECIPES = Path(__file__).resolve().parents[1] / "cookbook" / "recipes"
DAMS_RECIPE = RECIPES / "dams-2026-10-v2.yaml"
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
_touched = _dams["osm_reservoirs"]["touched"]
TOUCHED_KINDS = [tuple(k) for k in _touched["kinds"]]
TOUCH_DEG = _touched["touch_deg"]
TOUCH_MAX_KM2 = _touched["max_km2"]
RESERVOIR_NAMES = "(?i)(" + "|".join(_touched["reservoir_names"]) + ")"
KM_PER_DEG = 111.32
GDW_CARD = dict(_dams["gdw_card"])
OSM_CARD = dict(_dams["osm_card"])
WORKS_CARD = dict(_works["card"])
DAM_VALUES = {name: int(v) for v, name in DAMS["sprout"]["bands"]["kind"].items() if int(v) > 0}
WORK_VALUES = {name: int(v) for v, name in WORKS["sprout"]["bands"]["kind"].items() if int(v) > 0}
KINDS = dict(_works["kinds"])
SUBSTANCES = set(KINDS["pipeline"]["substance"])

# The card columns every dams row carries, from either source. Numbers from Global Dam Watch, names from both.
DAM_COLUMNS = ["kind", "source", "gdw_id", "name", "alt_name", "reservoir", "river", "country", "year", "height_m",
               "length_m", "area_km2", "capacity_mcm", "power_mw", "main_use", "operator", "start_date", "osm_id",
               "shown"]
# `shown` says where a dam's card is drawn (tiles only). A Global Dam Watch dam: `reservoir` when it has a Global Dam
# Watch reservoir, `wall` when an OpenStreetMap wall carries its card, otherwise `point`. The wall that carries it is
# a `wall` row too, with source gdw, the card, the wall's osm_id and shape. Other OpenStreetMap dams: `matched` or `own`.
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


def tagged_where() -> str:
    """An Overture base/water row tagged as a reservoir."""
    res = _dams["osm_reservoirs"]
    return f"(subtype = '{res['subtype']}' AND class IN ({quoted(res['classes'])}))"


def touchable_where() -> str:
    """A water polygon, pond or lake, which is a reservoir when an OpenStreetMap dam touches it."""
    kinds = " OR ".join(f"(subtype = '{s}' AND class = '{c}')" for s, c in TOUCHED_KINDS)
    return f"(({kinds}) AND ST_GeometryType(geometry)::VARCHAR LIKE '%POLYGON')"


def area_km2(geometry: str = "geometry") -> str:
    """The area of a lon/lat polygon in km², scaled at its centroid's latitude."""
    return (f"(ST_Area({geometry}) * {KM_PER_DEG} * {KM_PER_DEG} "
            f"* cos(radians(ST_Y(ST_Centroid({geometry})))))")


def touched_reservoir_where() -> str:
    """A touchable row that is a reservoir once a dam touches it: at most TOUCH_MAX_KM2, or named as a reservoir."""
    named = f"regexp_matches(coalesce({OSM_CARD['name']}, ''), '{RESERVOIR_NAMES}')"
    return f"({touchable_where()} AND ({area_km2()} <= {TOUCH_MAX_KM2} OR {named}))"


def osm_reservoir_where() -> str:
    """The rows that may be OpenStreetMap reservoirs: tagged, or touchable within the cap. In a seed, every touchable
    row is touched; the seed keeps the ones over the cap too, so the cap can change without a new seed."""
    return f"({tagged_where()} OR {touched_reservoir_where()})"


def dams_query(infra: str, water: str, gdw_dams: str, gdw_reservoirs: str, gdw_match: str | None = None,
               match: bool = True, home: bool = False, touch: bool = True, gdw_reservoir_ids: str | None = None) -> str:
    """Every kept dam and reservoir with its kind, source, value, card and geometry. Sources are table expressions.

    An OpenStreetMap dam near a Global Dam Watch dam is kept as a line, without a card of its own (it has gdw_id),
    and lends its name to that dam's card. `match=False` skips that match, which only the cards need.
    An OpenStreetMap reservoir is dropped when it meets a reservoir of `gdw_match` (by default `gdw_reservoirs`):
    a Batch block passes every Global Dam Watch reservoir its OpenStreetMap reservoirs reach, not only its own.
    With `home`, every source has a boolean `home` column and every row carries it: the tiles job writes a feature
    only from the block it belongs to, while reading the neighbours for the dam match.
    With `touch`, a water polygon, pond or lake is kept only where a dam of `infra` touches it. A seed keeps only the
    touched ones already, so the sprout and tiles jobs pass `touch=False`.
    `gdw_reservoir_ids` lists the Global Dam Watch reservoirs (column GDW_ID) for `shown`: the tiles job passes all of
    them, since a dam's reservoir may be stored in another block. By default `gdw_reservoirs`.
    """
    h = ", home" if home else ""
    osm_dams = _dams["osm_dams"]
    g = GDW_CARD
    gdw_cols = lambda: (  # noqa: E731
        f"gd.{g['gdw_id']} AS gdw_id, {gdw_value(g['reservoir'])} AS reservoir, {gdw_value(g['river'])} AS river, "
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
    # A Global Dam Watch card is named for the dam, with the OpenStreetMap name of a matched wall first: Global Dam
    # Watch keeps old names. A reservoir carries its dam's card.
    gdw_name = (f"coalesce(n.name, {gdw_value('gd.' + g['name'])}, {gdw_value('gd.' + g['reservoir'])}) AS name, "
                f"CASE WHEN n.name IS NOT NULL THEN {gdw_value('gd.' + g['name'])} END AS alt_name")
    return f"""
        WITH gd AS (SELECT * FROM {gdw_dams}),
        gr AS (SELECT * FROM {gdw_reservoirs}),
        res_ids AS (SELECT {g['gdw_id']} AS gdw_id FROM {gdw_reservoir_ids or 'gr'}),
        od AS (
            SELECT row_number() OVER () AS od_row, {o['name']} AS name, osm_id, source_tags, geometry{h} FROM {infra}
            WHERE subtype = '{osm_dams['subtype']}' AND class IN ({quoted(osm_dams['classes'])})
        ),
        od_match AS ({f"""
            SELECT od.*, (SELECT gd.{g['gdw_id']} FROM gd WHERE ST_DWithin(gd.geometry, od.geometry, {MATCH_DEG})
                          ORDER BY ST_Distance(gd.geometry, od.geometry) LIMIT 1) AS matched
            FROM od""" if match else "SELECT od.*, NULL::INTEGER AS matched FROM od"}
        ),
        -- The wall that carries the card of a Global Dam Watch dam without a Global Dam Watch reservoir: the nearest
        -- matched one, then the lowest osm_id, so every block that reads the dam chooses the same wall.
        card_wall AS (
            SELECT od_row, matched FROM (
                SELECT m.od_row, m.matched, row_number() OVER (
                    PARTITION BY m.matched ORDER BY ST_Distance(gd.geometry, m.geometry), m.osm_id, ST_AsWKB(m.geometry)) AS n
                FROM od_match m JOIN gd ON gd.{g['gdw_id']} = m.matched
                WHERE m.matched NOT IN (SELECT gdw_id FROM res_ids)
            ) WHERE n = 1
        ),
        wr AS (
            SELECT row_number() OVER () AS ow_row, *, {tagged_where()} AS tagged FROM {water} WHERE {osm_reservoir_where()}
        ),
        ow_touch AS ({f"""
            SELECT DISTINCT wr.ow_row FROM wr JOIN od ON ST_DWithin(od.geometry, wr.geometry, {TOUCH_DEG}) WHERE NOT wr.tagged""" if touch else "SELECT ow_row FROM wr"}
        ),
        ow AS (
            SELECT * EXCLUDE (tagged) FROM wr WHERE tagged OR ow_row IN (SELECT ow_row FROM ow_touch)
        ),
        ow_met AS (
            SELECT DISTINCT ow.ow_row FROM ow JOIN {gdw_match or gdw_reservoirs} gm ON ST_Intersects(gm.geometry, ow.geometry)
        ),
        osm_name AS (
            SELECT matched, min(name) AS name FROM od_match WHERE matched IS NOT NULL AND name IS NOT NULL GROUP BY 1
        )
        SELECT 'dam' AS kind, 'gdw' AS source, {gdw_name}, {gdw_cols()}, NULL AS osm_id, gd.geometry,
               CASE WHEN gd.{g['gdw_id']} IN (SELECT gdw_id FROM res_ids) THEN 'reservoir'
                    WHEN gd.{g['gdw_id']} IN (SELECT matched FROM card_wall) THEN 'wall' ELSE 'point' END AS shown{', gd.home' if home else ''}
        FROM gd LEFT JOIN osm_name n ON n.matched = gd.{g['gdw_id']}
        UNION ALL BY NAME
        SELECT 'reservoir' AS kind, 'gdw' AS source, {gdw_name}, {gdw_cols()}, NULL AS osm_id, gd.geometry{', gd.home' if home else ''}
        FROM gr gd LEFT JOIN osm_name n ON n.matched = gd.{g['gdw_id']}
        UNION ALL BY NAME
        SELECT 'dam' AS kind, 'gdw' AS source, {gdw_name}, {gdw_cols()}, w.osm_id, w.geometry, 'wall' AS shown{', w.home' if home else ''}
        FROM card_wall c JOIN od_match w ON w.od_row = c.od_row JOIN gd ON gd.{g['gdw_id']} = c.matched
        LEFT JOIN osm_name n ON n.matched = gd.{g['gdw_id']}
        UNION ALL BY NAME
        SELECT 'dam' AS kind, 'osm' AS source, name, NULL AS alt_name, {osm_cols}, osm_id, geometry, matched AS gdw_id,
               CASE WHEN matched IS NULL THEN 'own' ELSE 'matched' END AS shown{h}
        FROM od_match WHERE od_row NOT IN (SELECT od_row FROM card_wall)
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
