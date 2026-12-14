#!/usr/bin/env python3
"""The v3 dam features for all of South Africa, from the seed blocks that cover it, with the Water rules unchanged.

  python dams/features.py za      data/dams/features/{dams,works}-za.parquet, the home rows of the six blocks

The seed blocks are read from data/dams/seed/{infra,water}/<block>.parquet (copied once from the bucket, see
dams/README.md), and the Global Dam Watch seed and natural lakes from data/water/. Each block writes its home rows,
reading the other blocks as neighbours, as water/batch.py's tiles job does. The windows (orange, kruger, laos) are
already in data/water/features/.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "roads"))
sys.path.insert(0, str(HERE.parent / "tiles"))
sys.path.append(str(HERE.parent / "water"))

import seed as roads_seed  # noqa: E402  roads/seed.py


def load_water(name: str):
    """A water/ module by path: tiles/ and other folders on sys.path share its module names."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(f"water_{name}", HERE.parent / "water" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


water_tiles = load_water("tiles")

DATA = HERE.parent / "data" / "dams"
WATER = HERE.parent / "data" / "water"
ZA_BLOCKS = ["30S_010E", "30S_020E", "30S_030E", "40S_010E", "40S_020E", "40S_030E"]
ZA_BOUNDARY = HERE.parent / "data" / "seed" / "cropland-2024" / "boundary.geojson"  # geoBoundaries ADM0 ZAF


def block_bounds(block: str) -> tuple[float, float, float, float]:
    """A 10° block named by its south-west corner, such as 30S_030E: (west, south, east, north)."""
    lat, lon = block.split("_")
    south = -int(lat[:-1]) if lat.endswith("S") else int(lat[:-1])
    west = -int(lon[:-1]) if lon.endswith("W") else int(lon[:-1])
    return (west, south, west + 10, south + 10)


def features_za() -> dict:
    import duckdb

    started = time.perf_counter()
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; SET geometry_always_xy = true")
    gdw = {"barriers": str(WATER / "gdw-seed" / "barriers.parquet"),
           "reservoirs": str(WATER / "gdw-seed" / "reservoirs.parquet"),
           "lakes": str(WATER / "natural-lakes.parquet")}
    work = DATA / "work"
    work.mkdir(parents=True, exist_ok=True)
    counts = {}
    for block in ZA_BLOCKS:
        infra_home = str(DATA / "seed" / "infra" / f"{block}.parquet")
        others = [str(DATA / "seed" / "infra" / f"{b}.parquet") for b in ZA_BLOCKS if b != block]
        water_home = str(DATA / "seed" / "water" / f"{block}.parquet")
        sources = water_tiles.block_sources(con, block_bounds(block), infra_home, others, water_home, gdw)
        counts[block] = water_tiles.write_block_features(con, sources, work / f"dams-{block}.parquet",
                                                         work / f"works-{block}.parquet")
    out = DATA / "features"
    out.mkdir(parents=True, exist_ok=True)
    for layer in ("dams", "works"):
        parts = [str(p) for p in sorted(work.glob(f"{layer}-*.parquet"))]
        con.execute(f"COPY (SELECT * FROM read_parquet({water_tiles.files(parts)}, union_by_name = true)) "
                    f"TO '{out / f'{layer}-za.parquet'}' (FORMAT parquet, COMPRESSION zstd)")
        for p in parts:
            Path(p).unlink()
    record = {"blocks": counts, "wall_seconds": round(time.perf_counter() - started, 1),
              "peak_memory_bytes": roads_seed.peak_memory_bytes()}
    print(json.dumps(record))
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", choices=("za",))
    parser.parse_args()
    features_za()


if __name__ == "__main__":
    main()
