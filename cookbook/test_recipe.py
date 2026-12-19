"""The cookbook is the only hand-edited catalog.

Run: python -m pytest cookbook
"""
import re
from pathlib import Path

import yaml

RECIPES = Path(__file__).resolve().parent / "recipes"

SEED = "gs://nature-watch-bucket/seeds/cropland/glad/2024/v1/"
SPROUT = "gs://nature-watch-bucket/sprouts/cropland/2024/v1/cropland-2024-zaf.tif"
TILES = [
    "20S_010E.tif",
    "20S_020E.tif",
    "20S_030E.tif",
    "30S_010E.tif",
    "30S_020E.tif",
    "30S_030E.tif",
]


def crop_year_version() -> int:
    """The version of the ten crop year recipes. A corrections update renames all ten (tiles/updates.py)."""
    found = {int(m[1]) for p in RECIPES.glob("cropland-2024-v*.yaml") if (m := re.fullmatch(r"cropland-2024-v(\d+)\.yaml", p.name))}
    return max(found)


CROP = crop_year_version()


def load_recipes():
    files = sorted(RECIPES.glob("*.yaml"))
    return [(path.name, yaml.safe_load(path.read_text())) for path in files]


def test_the_catalog_lists_the_cropland_and_places_recipes():
    loaded = load_recipes()
    assert [name for name, _ in loaded] == [
        "buildings-2023-v1.yaml",
        "buildings-2023-v2.yaml",
        *[f"cropland-{year}-v{CROP}.yaml" for year in range(2015, 2024)],
        "cropland-2024-v2.yaml",
        "cropland-2024-v3.yaml",
        f"cropland-2024-v{CROP}.yaml",
        "cropland-2024.yaml",
        "dam-records-v2.yaml",
        "dams-2026-10-v1.yaml",
        "dams-2026-10-v2.yaml",
        "dams-2026-10-v3.yaml",
        "hansen-gfc-2025-v1.yaml",
        "mines-2026-10-v1.yaml",
        "oil-gas-sites-2026-10-v1.yaml",
        "pipelines-2026-10-v1.yaml",
        "places-ecoregions.yaml",
        "places-protected-areas.yaml",
        "places-recognitions.yaml",
        "power-lines-2026-10-v1.yaml",
        "power-sites-2026-10-v1.yaml",
        "railways-2026-10-v1.yaml",
        "roads-2026-10-v1.yaml",
        "water-works-2026-10-v1.yaml",
    ]
    recipe = dict(loaded)["cropland-2024.yaml"]
    assert recipe["id"] == "cropland-2024"
    assert recipe["year"] == 2024
    assert recipe["extent"] == "south-africa"


def test_the_places_recipe_names_the_protected_areas_archive():
    recipe = dict(load_recipes())["places-protected-areas.yaml"]
    assert recipe["id"] == "places-protected-areas"
    assert recipe["kind"] == "places"
    assert recipe["source"] == {
        "boundaries": "current",
        "publication_status": "published",
        "place_type": "conservation_area",
    }
    assert "facts" not in recipe
    assert recipe["stats"]["cropland_percent"] == {"stat_id": "crops_percent", "period_start": "2024-01-01"}
    assert recipe["tiles"]["path"] == (
        "gs://nature-watch-tiles/places/protected-areas/v1/places.pmtiles"
    )
    assert recipe["tiles"]["layer"] == "places"
    assert recipe["tiles"]["scheme"] == "pmtiles"
    assert recipe["tiles"]["min_zoom"] == 0
    assert recipe["tiles"]["max_zoom"] == 12
    assert recipe["tiles"]["properties"] == ["id", "area_km2", "cropland_percent", "area_role"]


def test_the_recognitions_recipe_names_its_archive():
    recipe = dict(load_recipes())["places-recognitions.yaml"]
    assert recipe["id"] == "places-recognitions"
    assert recipe["kind"] == "places"
    assert recipe["source"]["boundaries"] == "current"
    assert recipe["source"]["publication_status"] == "published"
    assert "conservation_area" not in recipe["source"]["place_type"]
    assert len(recipe["source"]["place_type"]) == 6
    assert "stats" not in recipe
    assert recipe["tiles"]["path"] == (
        "gs://nature-watch-tiles/places/recognitions/v1/recognitions.pmtiles"
    )
    assert recipe["tiles"]["layer"] == "recognitions"
    assert recipe["tiles"]["properties"] == ["id", "area_km2", "place_type_id"]


def test_recipe_names_the_seed_and_the_sprout_raster():
    recipe = dict(load_recipes())["cropland-2024.yaml"]
    assert recipe["seed"]["id"] == "seed-cropland-glad-2024-v1"
    assert recipe["seed"]["path"] == SEED
    assert recipe["seed"]["tiles"] == TILES
    assert recipe["sprout"]["id"] == "cropland-2024-v1"
    assert recipe["sprout"]["path"] == SPROUT
    assert "/published/" not in recipe["sprout"]["path"]
    assert recipe["grid"]["crs"] == "EPSG:4326"
    assert recipe["grid"]["pixel_size_deg"] == 0.00025
    assert recipe["grid"]["dtype"] == "uint8"
    assert recipe["seed"]["values"]["cropland"] == 100
    assert recipe["seed"]["values"]["other"] == 0
    assert recipe["seed"]["values"]["nodata"] is None
    assert recipe["seed"]["clip"]["file"] == "cropland-glad-2024-zaf.tif"
    assert recipe["seed"]["clip"]["nodata"] == 255
    assert recipe["seed"]["clip"]["boundary"]["name"] == "geoBoundaries ZAF ADM0"
    assert recipe["sprout"]["values"] == {"cropland": 1, "not_cropland": 0, "nodata": 255}
    assert recipe["sprout"]["outside_extent"] == "nodata"
    assert recipe["sprout"]["from_seed"] == {0: 0, 100: 1, 255: 255}
    assert recipe["tiles"]["path"] == "gs://nature-watch-tiles/cropland/2024/v1/"
    assert recipe["tiles"]["min_zoom"] == 0
    assert recipe["tiles"]["max_zoom"] == 12
    assert recipe["tiles"]["scheme"] == "xyz"
    assert recipe["tiles"]["tile_size"] == 256
    assert recipe["tiles"]["resampling"] == "max"
    assert recipe["tiles"]["encoding"] == "class-value"


def tile_sort_key(name):
    """North to south, then west to east. 000E is longitude 0."""
    lat_s, lon_s = name[:-4].split("_")
    lat = int(lat_s[:2]) * (1 if lat_s[2] == "N" else -1)
    lon = int(lon_s[:3]) * (1 if lon_s[3] == "E" else -1)
    return (-lat, lon)


def test_the_version_3_recipe_shares_the_seed_and_sprout_and_names_the_share_archive():
    loaded = dict(load_recipes())
    v2, v3 = loaded["cropland-2024-v2.yaml"], loaded["cropland-2024-v3.yaml"]
    assert v3["id"] == "cropland-2024-v3"
    for key in ("source", "year", "extent", "grid", "seed", "sprout"):
        assert v3[key] == v2[key], key
    tiles = v3["tiles"]
    assert tiles["path"] == "gs://nature-watch-tiles/cropland/2024/v3/cropland.pmtiles"
    assert (tiles["scheme"], tiles["tile_size"], tiles["min_zoom"], tiles["max_zoom"]) == ("pmtiles", 512, 0, 11)
    assert (tiles["resampling"], tiles["share_steps"], tiles["share_curve"], tiles["solid_zoom"]) == ("share", 7, "sqrt", 11)


def test_the_corrected_recipe_is_version_3_with_corrections():
    loaded = dict(load_recipes())
    v3, v4 = loaded["cropland-2024-v3.yaml"], loaded[f"cropland-2024-v{CROP}.yaml"]
    assert v4["id"] == f"cropland-2024-v{CROP}"
    for key in ("source", "year", "extent", "grid", "seed", "sprout"):
        assert v4[key] == v3[key], key
    tiles = dict(v4["tiles"])
    assert tiles.pop("path") == f"gs://nature-watch-tiles/cropland/2024/v{CROP}/cropland.pmtiles"
    assert tiles.pop("state_path") == f"gs://nature-watch-bucket/tiles/cropland/2024/v{CROP}/"
    assert tiles == {key: value for key, value in v3["tiles"].items() if key != "path"}
    assert v4["corrections"]["path"].startswith("gs://nature-watch-bucket/corrections/cropland/")
    assert len(v4["corrections"]["sha256"]) == 64


def test_the_global_recipe_names_version_2_and_every_source_tile():
    recipe = dict(load_recipes())["cropland-2024-v2.yaml"]
    assert recipe["id"] == "cropland-2024-v2"
    assert recipe["year"] == 2024
    assert recipe["extent"] == "global"
    assert recipe["source"]["download"] == "https://glad.umd.edu/datasets/annual-croplands/2024/"
    assert recipe["grid"]["crs"] == "EPSG:4326"
    assert recipe["grid"]["pixel_size_deg"] == 0.00025
    assert recipe["grid"]["dtype"] == "uint8"
    assert recipe["seed"]["id"] == "seed-cropland-glad-2024-v2"
    assert recipe["seed"]["path"] == "gs://nature-watch-bucket/seeds/cropland/glad/2024/v2/"
    assert "clip" not in recipe["seed"]
    assert recipe["seed"]["values"] == {"cropland": 100, "other": 0, "nodata": None}
    tiles = recipe["seed"]["tiles"]
    assert len(tiles) == 223
    assert len(set(tiles)) == 223
    assert tiles == sorted(tiles, key=tile_sort_key)
    assert set(TILES) <= set(tiles)
    assert "20S_020E.tif" in tiles
    assert "00N_000E.tif" in tiles
    assert "50S_070W.tif" in tiles
    assert "00N_010W.tif" not in tiles
    assert "60S_000E.tif" not in tiles
    for name in tiles:
        assert name.endswith(".tif")
        lat_s, lon_s = name[:-4].split("_")
        assert lat_s[2] in "NS" and lon_s[3] in "EW"
        assert len(lat_s) == 3 and len(lon_s) == 4
    assert recipe["sprout"]["id"] == "cropland-2024-v2"
    assert recipe["sprout"]["layout"] == "per-tile"
    assert recipe["sprout"]["path"] == (
        "gs://nature-watch-bucket/sprouts/cropland/2024/v2/cropland-2024.vrt"
    )
    assert recipe["sprout"]["tiles_path"] == (
        "gs://nature-watch-bucket/sprouts/cropland/2024/v2/tiles/"
    )
    assert "/published/" not in recipe["sprout"]["path"]
    assert recipe["sprout"]["values"] == {"cropland": 1, "not_cropland": 0, "nodata": 255}
    assert recipe["sprout"]["outside_extent"] == "nodata"
    assert recipe["sprout"]["from_seed"] == {0: 0, 100: 1}
    assert recipe["tiles"]["path"] == "gs://nature-watch-tiles/cropland/2024/v2/cropland.pmtiles"
    assert recipe["tiles"]["min_zoom"] == 0
    assert recipe["tiles"]["max_zoom"] == 12
    assert recipe["tiles"]["scheme"] == "pmtiles"
    assert recipe["tiles"]["encoding"] == "class-value"
    assert recipe["tiles"]["resampling"] == "q3"


def test_the_buildings_recipe_names_both_sources_and_the_merge():
    recipe = dict(load_recipes())["buildings-2023-v1.yaml"]
    assert recipe["id"] == recipe["sprout"]["id"] == "buildings-2023-v1"
    assert recipe["grid"] == {"crs": "EPSG:4326", "pixel_size_deg": 0.00025, "origin": [-180, 90]}
    assert recipe["seeds"]["google"]["path"] == "gs://nature-watch-bucket/seeds/buildings/google-temporal/2023/v1/"
    assert recipe["seeds"]["tempo"]["path"] == "gs://nature-watch-bucket/seeds/buildings/tempo/2023q4/v1/"
    assert recipe["sprout"]["path"] == "gs://nature-watch-bucket/sprouts/buildings/2023/v1/"
    assert recipe["sprout"]["bands"]["source"]["values"] == {"none": 0, "google": 1, "tempo": 2}
    assert recipe["sprout"]["google"]["value"] == "mean-presence"
    assert recipe["seeds"]["google"]["route"] == "earth-engine"
    assert recipe["seeds"]["google"]["block_count"] == 145
    assert recipe["seeds"]["tempo"]["route"] == "batch-mosaic"
    assert recipe["seeds"]["tempo"]["mosaic_zoom"] == 4
    assert recipe["sprout"]["tempo"]["seed_share"] > 0
    assert recipe["sources"]["tempo"]["tile_count"] == 822199
    assert recipe["sources"]["google"]["tile_count"] == 627480
    tiles = recipe["tiles"]
    assert tiles["path"] == "gs://nature-watch-tiles/buildings/2023/v1/buildings.pmtiles"
    assert (tiles["tile_size"], tiles["min_zoom"], tiles["max_zoom"], tiles["top_rule"]) == (512, 0, 12, "graded")
    assert (tiles["share_full"], tiles["parent"], tiles["empty"]) == (0.25, "mean", "drop")
    assert tiles["google_speckle"] == {"floor": 0.012, "seed_share": 0.15, "seed_radius_cells": 72}


def test_the_roads_recipe_names_the_release_levels_and_tiles():
    recipe = dict(load_recipes())["roads-2026-10-v1.yaml"]
    assert recipe["id"] == recipe["sprout"]["id"] == "roads-2026-10-v1"
    assert recipe["source"]["release"] == "2026-10-21.0"
    assert recipe["source"]["licence"] == "ODbL-1.0"
    assert recipe["grid"] == {"crs": "EPSG:4326", "pixel_size_deg": 0.00025, "origin": [-180, 90], "dtype": "uint8"}
    levels = recipe["roads"]["levels"]
    assert {name: level["value"] for name, level in levels.items()} == {"major": 4, "main": 3, "minor": 2, "track": 1}
    classes = [c for level in levels.values() for c in level["classes"]] + recipe["roads"]["by_surface"]["classes"]
    assert len(classes) == len(set(classes))
    assert not {"footway", "path", "steps", "cycleway", "bridleway", "pedestrian"} & set(classes)
    assert recipe["roads"]["by_surface"] == {"classes": ["unclassified", "unknown"], "paved": "minor", "otherwise": "track"}
    assert recipe["seed"]["path"] == "gs://nature-watch-bucket/seeds/roads/overture/2026-10-21.0/"
    assert recipe["sprout"]["path"] == "gs://nature-watch-bucket/sprouts/roads/2026-10/v1/"
    assert recipe["sprout"]["burn"] == "all_touched"
    assert list(recipe["sprout"]["bands"]) == ["level", "surface"]
    tiles = recipe["tiles"]
    assert tiles["path"] == "gs://nature-watch-tiles/roads/2026-10/v1/roads.pmtiles"
    assert (tiles["tile_size"], tiles["min_zoom"], tiles["max_zoom"]) == (512, 0, 11)
    assert (tiles["share_steps"], tiles["share_full"]) == (8, 0.25)


def test_the_energy_recipes_share_the_release_seed_and_grid():
    recipes = dict(load_recipes())
    lines, sites = recipes["power-lines-2026-10-v1.yaml"], recipes["power-sites-2026-10-v1.yaml"]
    for recipe in (lines, sites):
        assert recipe["id"] == recipe["sprout"]["id"]
        assert recipe["source"]["release"] == "2026-10-21.0"
        assert recipe["source"]["licence"] == "ODbL-1.0"
        assert recipe["grid"] == {"crs": "EPSG:4326", "pixel_size_deg": 0.00025, "origin": [-180, 90], "dtype": "uint8"}
        assert recipe["seed"]["path"] == "gs://nature-watch-bucket/seeds/infrastructure/overture/2026-10-21.0/"
    assert lines["sprout"]["path"] == "gs://nature-watch-bucket/sprouts/power-lines/2026-10/v1/"
    assert sites["sprout"]["path"] == "gs://nature-watch-bucket/sprouts/power-sites/2026-10/v1/"
    assert lines["tiles"]["path"] == "gs://nature-watch-tiles/energy/2026-10/v1/power-lines.pmtiles"
    assert sites["tiles"]["path"] == "gs://nature-watch-tiles/energy/2026-10/v1/power-sites.pmtiles"
    assert (lines["tiles"]["max_zoom"], lines["tiles"]["share_steps"], lines["tiles"]["share_full"]) == (11, 8, 0.1)
    assert (sites["tiles"]["min_zoom"], sites["tiles"]["point_max_zoom"], sites["tiles"]["max_zoom"]) == (2, 9, 14)
    assert sorted(lines["lines"]["voltage_classes"]) == [1, 2, 3, 4]
    groups = sites["sites"]["group_order"]
    assert set(groups) == {name for value, name in sites["sprout"]["bands"]["source"].items() if value > 0} - {"substation"}
    sources = [s for values in sites["sites"]["sources"].values() for s in values]
    assert len(sources) == len(set(sources))


def test_the_water_recipes_share_the_seeds_grid_and_archive():
    recipes = dict(load_recipes())
    v1, v2, works = recipes["dams-2026-10-v1.yaml"], recipes["dams-2026-10-v2.yaml"], recipes["water-works-2026-10-v1.yaml"]
    dams = recipes["dams-2026-10-v3.yaml"]
    for recipe in (v1, v2, dams, works):
        assert recipe["id"] == recipe["sprout"]["id"]
        assert recipe["grid"] == {"crs": "EPSG:4326", "pixel_size_deg": 0.00025, "origin": [-180, 90], "dtype": "uint8"}
        assert recipe["seed"]["infrastructure"]["path"] == "gs://nature-watch-bucket/seeds/infrastructure/overture/2026-10-21.0/"
    # Versions 1 and 2 stay as published. Version 2 (task 03b) adds the water behind dams, version 3 (task 03c) the water
    # named as a dam and the natural lakes: each a new seed, dams sprout and archive.
    assert v1["seed"]["water"]["path"] == works["seed"]["water"]["path"] == "gs://nature-watch-bucket/seeds/water/overture/2026-10-21.0/"
    assert v2["seed"]["water"]["path"] == "gs://nature-watch-bucket/seeds/water/overture/2026-10-21.0/v2/"
    assert dams["seed"]["water"]["path"] == "gs://nature-watch-bucket/seeds/water/overture/2026-10-21.0/v3/"
    assert v1["tiles"]["path"] == "gs://nature-watch-tiles/water/2026-10/v1/water.pmtiles"
    assert v2["tiles"]["path"] == "gs://nature-watch-tiles/water/2026-10/v2/water.pmtiles"
    assert dams["tiles"]["path"] == works["tiles"]["path"] == "gs://nature-watch-tiles/water/2026-10/v3/water.pmtiles"
    assert {k: v for k, v in dams.items() if k not in ("id", "seed", "sprout", "tiles", "dams")} == \
        {k: v for k, v in v1.items() if k not in ("id", "seed", "sprout", "tiles", "dams")}
    touched = dams["dams"]["osm_reservoirs"]["touched"]
    assert {k: touched[k] for k in ("kinds", "touch_deg", "max_km2")} == \
        {"kinds": [["water", "water"], ["pond", "pond"], ["lake", "lake"]], "touch_deg": 0.0001, "max_km2": 10}
    assert "водохранилищ" in v2["dams"]["osm_reservoirs"]["touched"]["reservoir_names"]
    names = dams["dams"]["osm_reservoirs"]["names"]
    assert {"dam", "tank", "açude*", "spaarbekken*"} <= set(names["reservoir_words"]) and "水库" in names["reservoir_parts"]
    assert names["pond_max_km2"] == 10 and "étang*" in names["pond_words"] and "beaver dam*" in names["not_words"]
    assert not {"lake", "meer", "pond", "waterhole"} & set(names["reservoir_words"] + names["pond_words"])
    assert dams["dams"]["natural_lakes"] == {"field": "LAKE_CTRL", "values": ["Yes"], "osm_reservoir_share": 0.5}
    assert v1["sprout"]["path"] == "gs://nature-watch-bucket/sprouts/dams/2026-10/v1/"
    assert v2["sprout"]["path"] == "gs://nature-watch-bucket/sprouts/dams/2026-10/v2/"
    assert dams["sprout"]["path"] == "gs://nature-watch-bucket/sprouts/dams/2026-10/v3/"
    assert dams["sources"]["gdw"]["licence"] == "CC-BY-4.0"
    assert dams["sources"]["overture"]["release"] == works["source"]["release"] == "2026-10-21.0"
    assert works["sprout"]["path"] == "gs://nature-watch-bucket/sprouts/water-works/2026-10/v1/"
    assert dams["sprout"]["bands"]["kind"] == {0: "none", 1: "reservoir", 2: "dam"}
    assert works["sprout"]["bands"]["kind"] == {0: "none", 1: "canal", 2: "weir", 3: "pipeline", 4: "wastewater"}
    assert set(works["works"]["kinds"]) == {"canal", "weir", "pipeline", "wastewater"}
    assert (dams["tiles"]["min_zoom"], dams["tiles"]["max_zoom"]) == (2, 13)


def test_the_mines_recipe_names_its_sources_bands_and_tiles():
    recipe = dict(load_recipes())["mines-2026-10-v1.yaml"]
    assert set(recipe["sources"]) == {"tang", "xu", "overture"}
    assert {s["licence"] for s in recipe["sources"].values()} == {"CC-BY-4.0", "ODbL-1.0"}
    assert recipe["sources"]["overture"]["release"] == "2026-10-21.0"
    assert recipe["mines"]["osm"]["classes"] == ["quarry", "landfill"]
    assert list(recipe["mines"]["osm"]["groups"]) == ["ash", "mine_waste", "landfill"]
    assert recipe["grid"] == {"crs": "EPSG:4326", "pixel_size_deg": 0.00025, "origin": [-180, 90], "dtype": "uint8"}
    assert set(recipe["sprout"]["bands"]) == {"sources", "since"}
    assert sorted(recipe["sprout"]["bands"]["sources"]) == [1, 2, 4, 8, 16, 32]
    assert recipe["sprout"]["path"] == "gs://nature-watch-bucket/sprouts/mines/2026-10/v1/"
    assert recipe["tiles"]["path"] == "gs://nature-watch-tiles/mines/2026-10/v1/mines.pmtiles"
    assert recipe["tiles"]["layers"]["mines"] == {"point_max_zoom": 7, "card_min_zoom": 10}
    merge = recipe["tiles"]["merge"]
    assert sorted(merge["kind_order"]) == sorted(["mine", "quarry", "mine_waste", "ash", "landfill"])
    assert merge["card"] == ["names", "operators", "resources", "area_km2"]


def test_the_ten_crop_year_recipes_differ_only_in_the_year_and_the_seed_path():
    loaded = dict(load_recipes())

    def without_year(value, year):
        if isinstance(value, dict):
            return {key: without_year(item, year) for key, item in value.items()}
        if isinstance(value, list):
            return [without_year(item, year) for item in value]
        if isinstance(value, str):
            return value.replace(str(year), "<year>")
        return value

    def shape(year):
        recipe = loaded[f"cropland-{year}-v{CROP}.yaml"]
        assert recipe["year"] == year
        seed = {key: item for key, item in recipe["seed"].items() if key not in ("id", "path")}
        return without_year({**recipe, "year": None, "seed": seed}, year)

    for year in range(2015, 2024):
        recipe = loaded[f"cropland-{year}-v{CROP}.yaml"]
        assert shape(year) == shape(2024), year
        assert recipe["seed"]["id"] == f"seed-cropland-glad-{year}-v1"
        assert recipe["seed"]["path"] == f"gs://nature-watch-scratch-west1/seeds/cropland/glad/{year}/v1/"
        assert recipe["tiles"]["path"] == f"gs://nature-watch-tiles/cropland/{year}/v{CROP}/cropland.pmtiles"


def test_the_hansen_recipe_names_the_copied_release_and_the_threshold():
    recipe = dict(load_recipes())["hansen-gfc-2025-v1.yaml"]
    assert recipe["source"]["release"] == "GFC-2025-v1.13"
    assert recipe["source"]["licence"] == "CC BY 4.0"
    assert recipe["grid"] == {"crs": "EPSG:4326", "pixel_size_deg": 0.00025, "origin": [-180, 90]}
    seed = recipe["seed"]
    assert seed["path"] == "gs://nature-watch-bucket/seeds/hansen/gfc/2025-v1.13/"
    assert seed["route"] == "copy-as-is"
    assert set(seed["layers"]) == {"lossyear", "treecover2000"}
    assert seed["layers"]["lossyear"]["tile_count"] == 280
    assert seed["layers"]["treecover2000"]["tile_count"] == 504
    assert recipe["loss"]["treecover_threshold_percent"] == 10
