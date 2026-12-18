"""Checks for the comparison of years. No network.

Run: python -m pytest sprout
"""
import pytest

import compare_years

BIG = compare_years.TILE_MIN_PIXELS


def test_a_small_change_is_not_flagged():
    row = compare_years.compare({2015: {"a.tif": BIG * 10, "b.tif": BIG}, 2016: {"a.tif": BIG * 10, "b.tif": int(BIG * 1.1)}})[0]
    assert (row["from"], row["to"], row["flagged"], row["tiles"]) == (2015, 2016, False, [])


def test_a_world_change_and_a_tile_change_are_flagged():
    row = compare_years.compare({2016: {"a.tif": BIG * 2, "b.tif": 0}, 2015: {"a.tif": BIG, "b.tif": BIG * 3}})[0]
    assert row["from"] == 2015
    assert row["flagged"]
    assert [tile["tile"] for tile in row["tiles"]] == ["b.tif", "a.tif"]
    assert row["tiles"][0]["change"] == -1


def test_a_tile_with_little_cropland_is_not_flagged():
    years = {2015: {"a.tif": BIG * 10, "b.tif": 10}, 2016: {"a.tif": BIG * 10, "b.tif": 1000}}
    assert compare_years.compare(years)[0]["tiles"] == []


def test_every_tile_needs_a_record():
    recipe = compare_years.recipe_of(2015)
    records = [{"tile": tile, "counts": {"0": 5, "1": 2}} for tile in recipe["seed"]["tiles"]]
    records[0]["counts"] = {"0": 7}
    counts = compare_years.counts_of(recipe, records)
    assert counts["70N_160W.tif"] == 0 and sum(counts.values()) == 222 * 2
    with pytest.raises(SystemExit, match="do not match"):
        compare_years.counts_of(recipe, records[1:])
