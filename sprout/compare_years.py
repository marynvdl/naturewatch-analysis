#!/usr/bin/env python3
"""Compare the cropland pixel counts of several years, from the records beside the sprout tiles.

  python sprout/compare_years.py 2015 2024

It prints each year's cropland pixels and the change from each year to the next, for the world and for each
10 degree tile, and flags the large changes. It reads 223 small records a year and no raster.

These are pixel counts, not areas. A pixel covers less ground away from the equator, so the world's change in
pixels is not its change in square kilometres. Inside one 10 degree tile the two are close.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import cropland

WORLD_CHANGE = 0.05
TILE_CHANGE = 0.20
TILE_MIN_PIXELS = 10_000_000  # in either year, so a tile that loses all its cropland still counts


def recipe_of(year: int) -> dict:
    # The newest version: a corrections update renames the ten recipes (tiles/updates.py). Seed and sprout stay.
    recipes = cropland.ROOT / "cookbook" / "recipes"
    path = max(recipes.glob(f"cropland-{year}-v*.yaml"), key=lambda p: int(p.stem.rsplit("-v", 1)[1]))
    return cropland.load_recipe(path)


def counts_of(recipe: dict, records: list[dict]) -> dict[str, int]:
    """Cropland pixels by tile. Every tile of the recipe needs a record."""
    value = str(recipe["sprout"]["values"]["cropland"])
    counts = {record["tile"]: int(record["counts"].get(value, 0)) for record in records}
    if set(counts) != set(recipe["seed"]["tiles"]):
        differing = sorted(set(counts) ^ set(recipe["seed"]["tiles"]))
        raise SystemExit(f"{recipe['id']}: the records do not match the recipe's tiles, for example {differing[0]}")
    return counts


def change(before: int, after: int) -> float:
    if before == 0:
        return 0.0 if after == 0 else float("inf")
    return after / before - 1


def compare(years: dict[int, dict[str, int]]) -> list[dict]:
    """One row for each pair of neighbouring years, with the flagged tiles, largest pixel change first."""
    rows = []
    ordered = sorted(years)
    for first, second in zip(ordered, ordered[1:]):
        before, after = years[first], years[second]
        tiles = [
            {"tile": tile, "before": before[tile], "after": after[tile], "change": change(before[tile], after[tile])}
            for tile in before
            if max(before[tile], after[tile]) >= TILE_MIN_PIXELS
            and abs(change(before[tile], after[tile])) > TILE_CHANGE
        ]
        tiles.sort(key=lambda row: -abs(row["after"] - row["before"]))
        world = change(sum(before.values()), sum(after.values()))
        rows.append({"from": first, "to": second, "change": world, "flagged": abs(world) > WORLD_CHANGE, "tiles": tiles})
    return rows


def fetch_records(recipe: dict, folder: Path) -> list[dict]:
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.json"):
        old.unlink()
    cropland.gcloud(["storage", "cp", cropland.gs_join(recipe["sprout"]["tiles_path"], "*.json"), str(folder)])
    return [json.loads(path.read_text()) for path in sorted(folder.glob("*.json"))]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("years", type=int, nargs="+")
    args = parser.parse_args()
    if len(set(args.years)) < 2:
        parser.error("give at least two years")
    years = {}
    for year in sorted(set(args.years)):
        recipe = recipe_of(year)
        folder = cropland.ROOT / "data" / "sprout" / recipe["id"] / "compare"
        years[year] = counts_of(recipe, fetch_records(recipe, folder))
    for year, counts in years.items():
        print(f"{year}  {sum(counts.values()):>16,} cropland pixels")
    for row in compare(years):
        mark = "  FLAG" if row["flagged"] else ""
        print(f"{row['from']} to {row['to']}: world {row['change']:+.2%}{mark}, {len(row['tiles'])} tiles flagged")
        for tile in row["tiles"]:
            print(f"  {tile['tile'].removesuffix('.tif')}  {tile['before']:>13,} to {tile['after']:>13,}  {tile['change']:+.1%}")


if __name__ == "__main__":
    main()
