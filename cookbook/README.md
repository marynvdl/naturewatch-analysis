# Cookbook

How the pipelines fit together is [`docs/pipelines.md`](../docs/pipelines.md). Recipes for Sooty Earth layers and place archives. `recipes/` is the only catalog edited by hand. Later steps read a recipe. They do not grow a second inventory.

Fire exports stay at `gs://nature-watch-bucket/COGS/fire/`. The 2015 and 2019 crop tiles stay at `gs://nature-watch-tiles/crop/`. New layers use the prefixes below.

## Paths

`gs://nature-watch-bucket` is private. Public access prevention is enforced. Map tiles stay on the public bucket `gs://nature-watch-tiles`.

| Role | Pattern |
| --- | --- |
| Seed | `gs://nature-watch-bucket/seeds/<product>/<source>/<year>/v<n>/` |
| Sprout | `gs://nature-watch-bucket/sprouts/<product>/<year>/v<n>/<product>-<year>-<extent>.tif` |
| Tiles | `gs://nature-watch-tiles/<product>/<year>/v<n>/{z}/{x}/{y}.png` |
| Places | `gs://nature-watch-tiles/places/<type>/v<n>/places.pmtiles` |

The sprout object is the published raster. Facts count its class pixels. Tiles are built from it and written to `nature-watch-tiles`. A recipe can name one PMTiles archive instead of the `{z}/{x}/{y}.png` pattern. The static STAC files for a version go in that same `v<n>/` prefix and point at the sprout. There is no separate published copy.

Ids:

- Seed: `seed-<product>-<source>-<year>-v<n>`, for example `seed-cropland-glad-2024-v1`
- Sprout: `<product>-<year>-v<n>`, for example `cropland-2024-v1`
- Recipe file and recipe id: the sprout id, for example `recipes/cropland-2024-v2.yaml` with id `cropland-2024-v2`

A version is a folder, so the next version can sit beside this one. A new raster recipe uses the sprout id as its file name and its id. A new source year is a new sprout id, such as `cropland-2025-v1`. `recipes/cropland-2024.yaml` is the version 1 South Africa record and keeps that name. While two versions of a year are both read, both files stay in `recipes/`. When a version is no longer read, move its recipe out of `recipes/`. A place archive keeps its own file name, such as `places-protected-areas.yaml`.

## Adding a recipe

Write the paths and the sprout classes when the recipe is added. The sprout classes are the published values: for cropland, 1 is cropland, 0 is other land, and 255 is nodata.

Read one sample before the bulk download. The sample is the smallest piece the publisher distributes, such as one tile. Record the source codes from that sample. The seed step then checks the remaining files against the recipe. Where the publisher’s page and the sample disagree, the recipe keeps the sample.

## cropland-2024

`recipes/cropland-2024.yaml` names the GLAD annual cropland 2024 seed and the South Africa sprout. The seed tiles are the six 10° files whose cells meet mainland South Africa. A `.keep` object in each prefix marks the folder. It is not a raster. The seed step copies the tile names in the recipe, and the clip named beside them, into the seed prefix.

`sprout/cropland.py` writes the sprout file from the seed clip. Its classes are 1 for cropland, 0 for other land, and 255 for nodata, including land outside South Africa. `tiles/cropland.py` reads that sprout and writes class-value tiles for zooms 0–12. The tile prefix is on the recipe. Seed value 100 is cropland and maps to sprout value 1. Seed value 0 is everything else and maps to sprout value 0. Clip value 255 is nodata and stays 255. The source tiles set no nodata value. `seed/cropland.py` downloads the tiles, checks them, and writes a mainland South Africa clip under the seed path. Pixels outside that boundary are 255 in the clip. That 255 is not a GLAD code.

## cropland-2024-v2

`recipes/cropland-2024-v2.yaml` names the global GLAD annual cropland 2024 seed and sprout. Its id is `cropland-2024-v2`, the same as its sprout id. `cropland-2024.yaml` stays the version 1 record. The seed path is `gs://nature-watch-bucket/seeds/cropland/glad/2024/v2/`. The seed tiles are the 223 files on the publisher’s 2024 index, read on 30 October 2026. There is no country clip. A 10° tile that index does not list is absent. Inside a listed tile, 0 stays other land.

The sprout is one COG per seed tile under `gs://nature-watch-bucket/sprouts/cropland/2024/v2/tiles/`, with a VRT over them at `gs://nature-watch-bucket/sprouts/cropland/2024/v2/cropland-2024.vrt`. `sprout.layout` is `per-tile`, `sprout.path` is the VRT, and `sprout.tiles_path` is the folder. Its id is `cropland-2024-v2`. The tile COGs carry full-resolution classes and no overviews. Source 100 maps to 1 and source 0 maps to 0. The display object is `gs://nature-watch-tiles/cropland/2024/v2/cropland.pmtiles`, zooms 0–12, scheme `pmtiles`, encoding class-value. Resampling is `q3`.

## cropland-2024-v3

`recipes/cropland-2024-v3.yaml` names the version 3 tiles of the same seed and sprout. Its id is `cropland-2024-v3`. The display object is `gs://nature-watch-tiles/cropland/2024/v3/cropland.pmtiles`: 512 px palette tiles, zooms 0–11, resampling `share`, 8 shades on a √share curve, solid from zoom 11. The live app still reads v2 until the app task points at v3.

`20S_020E.tif` was opened on 22 October 2026, before the other South Africa tiles. Every pixel is 0 or 100, and the file sets no nodata value. That file is on the 2024 index. The publisher’s page names only value 100. The recipe keeps the sample.

## places-protected-areas

`recipes/places-protected-areas.yaml` names the protected-area PMTiles archive. It is not a raster year. `places/protected_areas.py` reads `places.geom` and the stored cropland percent from the app database and writes `gs://nature-watch-tiles/places/protected-areas/v1/places.pmtiles`. The map paints the layer in the client. A later place type adds another recipe and another object path.

## Checks

```bash
python -m pytest cookbook
```

Dependencies are listed in `requirements.txt`.

## Cost for this step

Two prefix markers in `nature-watch-bucket`, 49 bytes each, 98 bytes stored in total. No raster was downloaded or written. No virtual machine was started. Wall time and peak memory do not apply to a catalog step. Adding the global recipe stored no further objects. No transfer was started and no Batch job was submitted.

## Expected seed storage for cropland 2024 global

The version 1 prefix is 150,779,952 bytes, which includes the 49-byte `.keep` marker. The clip is 38,478,988 bytes. The six 10° tiles are 112,300,915 bytes. For 223 tiles that is 112,300,915 × 223 / 6, or 4,173,850,674 bytes and 1/6 byte. The recorded expectation before the transfer was 4,173,850,674 bytes. Compressed sizes on the publisher’s index are not equal, so this scaled the version 1 total. It was not a measured sum of the 223 files.

The transfer on 30 October 2026 stored 5,289,882,209 bytes. The run record is [`seed/README.md`](../seed/README.md).

The sprout and the PMTiles archive are later steps. They are not in this figure.

## buildings-2023-v1

`recipes/buildings-2023-v1.yaml` names the Buildings 2023 seeds, sprout and tiles: Google Open Buildings 2.5D Temporal 2023 where Google has data, otherwise Microsoft TEMPO 2023 Q4. The measurements behind the Google value, the TEMPO seed rule and the grid are in [`buildings/README.md`](../buildings/README.md).

### Expected cost, written 17 November 2026 before any transfer, export or job

**Google: Earth Engine, mean presence. Chosen.** For each sprout cell, Earth Engine averages `building_presence` over the 2023 images at the sprout grid. It reads its own mean pyramid, so no 0.5 m pixel is processed. One export task per 10° block writes a COG to the Google seed path. 145 blocks of 10° meet a Google 2023 tile.

- Interactive profiles of six whole boxes (25 and 36 km²) took 0.092–0.130 EECU-seconds each, 0.0030–0.0042 per km². Over the 75.3 million km² of Google tile footprints (union on a 0.05° grid, including nodata) that is about 60–90 EECU-hours.
- Project `nature-watch-387210` is `REGISTERED_NOT_COMMERCIALLY`. Noncommercial use is not billed. The export uses its monthly EECU quota.
- Output: one byte per cell at 0.00025°, about 97 billion cells, mostly 0 or nodata. Expected 5–20 GB compressed, under $0.50 a month in `nature-watch-bucket`.

**Routes not chosen**, all for the same sprout grid:

| Route | Value per cell | Estimate | Built km² vs 0.5 m threshold |
| --- | --- | --- | --- |
| Earth Engine, threshold 4 m pixels at 0.45, then average | share of 4 m pixels at or above 0.45 | 1,800–3,200 EECU-hours | −5 to −8% |
| Earth Engine, threshold 2 m pixels, then average | share of 2 m pixels | 7,500–13,500 EECU-hours | −1 to −2% |
| Earth Engine, threshold 0.5 m pixels, then average | share of 0.5 m pixels | 100,000–171,000 EECU-hours | reference |
| Batch on Google's public COGs, 0.5 m | share of 0.5 m pixels | 2,600–6,100 spot vCPU-hours, about $40–120 | reference |
| Batch, 1 m overview | share of 1 m pixels | about half the 0.5 m Batch route | −2% |

The Batch route reads 627,480 tiles of 25,000 × 25,000 px in 151 manifests. A sample of 40 of the 14,081 tile folders (1,752 tiles) averaged 29.3 MB per tile for three bands, so about 18.4 TB for 2023 and about 6 TB for band 3. The bucket is `US` multi-region and not requester pays, so reading it costs this project nothing. Decoding and thresholding one full tile took 16 CPU-seconds on the laptop.

**TEMPO 2023 Q4.** 822,199 tiles of 256 × 256 px float32 in the index `https://opendata.aiforgood.ai/building-density/tile_index.gpkg` (384 MB, read 16 November 2026). HEAD on a random sample of 490 tiles gave a mean of 13,317 bytes (median 4,981, largest 208,961), so about 11 GB for all of them. Stored one by one, the 822,199 objects would cost about $8 in write operations. Task 02 instead fetches them in one Batch job and stores band 1 as zoom 4 mosaics. Its expected cost is in [`seed/README.md`](../seed/README.md).

The sprout and the PMTiles archive are later steps. They are not in these figures.

## roads-2026-10-v1

`recipes/roads-2026-10-v1.yaml` names the Roads seed, sprout and tiles from Overture release `2026-10-21.0`. The level rules, the burn rule, the tile encoding and the sample figures are in [`roads/README.md`](../roads/README.md).

### Expected cost, written 17 November 2026 before any job

Scaled from the task 01 sample. The global count comes from the Parquet footers (`roads/seed.py footers`): 353,327,860 transportation segments in 128 files, 71,962,027,313 compressed bytes, with rows in 272 blocks of 10°. A read of the `subtype` and `class` columns of 4 random files (10,949,955 rows) found 82.4% in the kept road classes, so about 291 million seed rows. Overture's bucket is AWS Open Data and not requester pays, and Google Cloud does not charge for data coming in, so reading it costs this project nothing. Storage is priced at $0.023 per GB a month, as above.

| Step | Work | Machine and time | Compute | Stored | Storage a month |
| --- | --- | --- | --- | --- | --- |
| Seed (task 02) | DuckDB reads the release once, at most 72 GB, and writes GeoParquet split by 10° block | one spot `e2-standard-8`, `europe-west1`, 1–2 hours | about $0.10–0.30 | about 37 GB (129 bytes a row, as in the dense window) | about $0.86 |
| Sprout (task 02) | burn 272 blocks of 10° (40,000 × 40,000 cells each) and write COGs, a VRT and STAC | 8 spot tasks, 4–6 task-hours in all, 16 GB memory a block or 4 strips a block | about $0.15–0.40 | 2.5–3.5 GB | about $0.06–0.08 |
| Tiles (task 03) | top zoom 11 rendered from the sprout VRT, lower zooms reduced, sharded as cropland version 3 | spot `e2-standard-2` shards, 4–12 task-hours, plus merge and verify | about $0.30–0.80 | 1.5–4 GB | about $0.03–0.09 |

How the ranges were made:

- **Road length.** The dense window averages 157 m a segment. At 150–250 m a segment, 291 million segments are 44–73 million km of road.
- **Sprout.** The dense window has 42.2 road cells per km and stores 0.78 bytes per road cell, so 1.8–3.1 billion road cells and 1.4–2.4 GB. Empty land adds about 37 KB per square degree (the sparse window), about 1 GB over the 272 blocks. One block's array is 1.6 GB, and the decode holds about 8 GB, so a block runs on a 16 GB machine or in 4 strips. Writing scales from 1.6 s per 64 million cells.
- **Tiles.** The dense window stores 0.73 bytes per road cell at top zoom 11, the sparse one 2.5. Land with roads is taken as 100 million km², and a 512 px zoom 11 tile covers about 230 km² at a typical latitude, so about 435,000 top-zoom tiles and 580,000 in all. Cropland version 3 did 31 top-zoom tiles a second per shard. Roads warps twice per tile, so 10–30.
- Spot prices are about $0.03–0.04 an hour for `e2-standard-2` and four times that for `e2-standard-8`. The submit step checks the current price.

One-off compute is about $0.5–1.5. The seed is most of the storage. Overture does not keep every release in its public bucket, so the seed is what keeps this snapshot rebuildable. The user chose on 17 November 2026 to keep the whole seed, `id` included.

## power-lines-2026-10-v1 and power-sites-2026-10-v1

`recipes/power-lines-2026-10-v1.yaml` and `recipes/power-sites-2026-10-v1.yaml` name the Energy layer's seed, sprouts and tiles from Overture release `2026-10-21.0`. They share one seed of every `base/infrastructure` subtype. The rules, the Global Renewables Watch comparison and the sample figures are in [`energy/README.md`](../energy/README.md).

### Expected cost, written 27 November 2026 before any job

Scaled from the task 01 sample. The footers (`energy/seed.py footers`) give 158,979,260 infrastructure rows in 16 files and 4,608 row groups, 13,888,744,176 compressed bytes. A footer has no subtype counts, and the rows are not sorted by subtype, so the share that is power comes from the windows: 16% of rows in Gironde and 86% in the Karoo, with 4.8% and 20% in the kept classes. Reading Overture costs this project nothing, as for roads. Storage is $0.023 per GB a month.

| Step | Work | Machine and time | Compute | Stored | Storage a month |
| --- | --- | --- | --- | --- | --- |
| Seed (task 02) | DuckDB reads the theme once, 13.9 GB, and writes GeoParquet split by 10° block, as roads | spot `e2-standard-4`, 1–2 task-hours | about $0.05–0.20 | about 13 GB (the window seeds are 94% of the raw read) | about $0.30 |
| Sprouts (task 02) | burn `power-lines` and `power-sites` per 10° block, with VRTs and STAC | spot `e2-highmem-2`, 5–15 task-hours | about $0.20–0.60 | 0.3–1.3 GB | under $0.03 |
| Power-lines tiles (task 03) | the roads shard and merge flow, top zoom 11 | spot `e2-standard-2` shards, 5–12 task-hours, plus a merge | about $0.25–0.60 | 0.5–1.5 GB | about $0.01–0.03 |
| Power-sites tiles (task 03) | write the kept sites from the seed, then one Tippecanoe run | one spot `e2-highmem-4`, 1–3 hours | about $0.05–0.20 | 0.5–2.5 GB | about $0.01–0.06 |

How the ranges were made:

- **Seed.** The roads seed read 72 GB and 353 million rows in about 3 task-hours with start-up. This theme is a fifth of the bytes and less than half the rows.
- **Kept power features.** 159 million rows at 5–20% kept gives 8–32 million lines and sites. Roads had 307 million.
- **Sprouts.** A block's time is mostly its 40,000 × 40,000-cell array, not its features. About 250–350 blocks have power features. At 30–90 s a block for each sprout, that is 5–15 task-hours. The windows store 1.1 bytes a line cell and 1.2–3.2 bytes a site cell.
- **Power-lines tiles.** Roads took 16.6 task-hours for 4.0 billion road cells. Lines have far fewer cells, but they cross many tiles thinly, and a tile's cost is mostly its warps, so the time is taken as a third to two thirds of the roads run. The windows store 1.8 bytes a line cell in the archive.
- **Power-sites tiles.** 1–4 million sites at 330–580 bytes each in the windows' archives.

One-off compute is about $0.55–1.6. The seed is most of the storage, about $0.35–0.40 a month in all. A column read of `subtype` and `class` from a few files in the task 02 pilot would narrow the kept share before the full run.

## dams-2026-10-v1 and water-works-2026-10-v1

`recipes/dams-2026-10-v1.yaml` and `recipes/water-works-2026-10-v1.yaml` name the Water layer's seeds, sprouts and one archive. Dams and reservoirs come from Global Dam Watch v1.0 and OpenStreetMap; water works from OpenStreetMap. Both read the Energy seed of `base/infrastructure` and a new seed of Overture `base/water`. The dataset comparison, the rules and the sample figures are in [`water/README.md`](../water/README.md).

### Expected cost, written 2 December 2026 before any job

Scaled from the task 01 sample. The `base/water` footers (`data/water/footers-base-water.json`) give 66,814,038 rows in 32 files and 4,480 row groups, 28,779,312,170 compressed bytes. The windows keep 34% of their `base/water` rows (reservoirs, canals and wastewater), but streams and rivers are a larger share of the world than of the windows, so the kept share is taken as 10–34%. The Energy seed holds 1,056,858 `water` rows (dams and weirs are 92–98% of them in the windows) and 2,180,019 `utility` rows (water pipelines about 5%). Reading Overture costs this project nothing. Storage is $0.023 per GB a month.

| Step | Work | Machine and time | Compute | Stored | Storage a month |
| --- | --- | --- | --- | --- | --- |
| Water seed (task 02) | DuckDB reads `base/water` once, 28.8 GB, and keeps the reservoir, canal and wastewater rows as GeoParquet by 10° block | spot `e2-standard-4`, 2–4 task-hours | about $0.15–0.30 | 3–10 GB | about $0.07–0.23 |
| Global Dam Watch seed (task 02) | the 57 MB geodatabase as two GeoParquet files, written on the laptop and uploaded | laptop | none | about 0.06 GB | under $0.01 |
| Sprouts (task 02) | burn `dams` and `water-works` per 10° block, with VRTs and STAC | spot `e2-highmem-2`, 4–8 task-hours | about $0.20–0.40 | 1.4–3 GB | about $0.03–0.07 |
| Tiles (task 03) | write the kept features, then one Tippecanoe run for `water.pmtiles` | one spot `e2-standard-8`, 1–3 hours | about $0.10–0.30 | 1.5–4 GB | about $0.04–0.09 |

How the ranges were made:

- **Water seed.** The Energy seed read 13.9 GB and 159 million rows in about 1.3 machine-hours with start-up. This theme is twice the bytes and less than half the rows.
- **Kept features.** About 1 million dams and weirs, 0.1–0.2 million water pipelines, and 3–10 million reservoirs, canals and wastewater ponds, with Global Dam Watch's 76,440 dams and reservoirs.
- **Sprouts.** As Energy: a block's time is mostly its 40,000 × 40,000-cell arrays, two passes a layer here. About 300–400 blocks have water features. Each block COG carries about 1.9 MB of empty tiles, and the windows add 120–200 KB of `dams` and 90–110 KB of `water-works` per 4 square degrees.
- **Tiles.** 4–11 million features at 366–378 bytes each in the windows' archives.

One-off compute is about $0.45–1.0. Storage is about $0.15–0.40 a month in all, most of it the water seed.


## railways-2026-10-v1

`recipes/railways-2026-10-v1.yaml` names the railways seed, sprout and tiles of the Transport layer from Overture release `2026-10-21.0`. The rules and the sample figures are in [`railways/README.md`](../railways/README.md).

### Expected cost, written 4 December 2026 before any job

Scaled from the task 01 sample and the Roads and Energy runs. `railways/seed.py count` gives about 1.9 million kept rows: 1,480,724 `standard_gauge`, 30,801 `narrow_gauge` and most of 400,060 `unknown` (98.5% of Gauteng's are flagged). Rail is spread through the segment files, so the seed reads the release as Roads did. Reading Overture costs this project nothing. Storage is $0.023 per GB a month.

| Step | Work | Machine and time | Compute | Stored | Storage a month |
| --- | --- | --- | --- | --- | --- |
| Seed (task 02) | DuckDB reads the segment theme once, at most 72 GB, keeps the rail rows and writes GeoParquet split by 10° block | spot `e2-standard-8`, 1–2 task-hours | about $0.10–0.30 | about 0.5 GB (277 bytes a row in Gauteng) | about $0.01 |
| Sprout (task 02) | burn `railways` per 10° block, with a VRT and STAC | spot `e2-highmem-2`, 2–4 task-hours | about $0.10–0.20 | 0.5–0.8 GB | about $0.01–0.02 |
| Tiles (task 03) | the roads shard and merge flow with the railways encoding, top zoom 11 | spot `e2-standard-2` shards, 3–8 task-hours, plus a merge | about $0.15–0.40 | 0.2–0.6 GB | about $0.01 |

How the ranges were made:

- **Seed.** The roads seed read 72 GB and 353 million rows. Rail needs the same read for 0.5% of the rows, so the time is the read, not the writing.
- **Sprout.** A block's time is mostly its 40,000 × 40,000-cell array. The Energy power-lines sprout had 266 blocks and stored 794 MB, mostly empty 512-pixel tiles at about 3 MB a block; rail meets about 250 blocks.
- **Tiles.** Power lines took 471 shards and stored 625 MB. Rail has fewer line cells: about 1.9 million rows at 22 cells a row in Gauteng and 200 in Gabon. The windows store 1.7–2.8 bytes a rail cell in the archive.

One-off compute is about $0.35–0.90, and storage about $0.03 a month.

## mines-2026-10-v1

`recipes/mines-2026-10-v1.yaml` names the Mines seed, sprout and tiles: Tang and Werner 2023, Xu et al. 2026 version 3, and every OpenStreetMap quarry and landfill from Overture `base/land_use` release `2026-10-21.0`. The dataset comparison, the rules and the sample figures are in [`mines/README.md`](../mines/README.md).

### Expected cost, written 5 December 2026 before any job

Scaled from the task 01 sample and the Water and Energy runs. The land-use footers give 56,446,032 rows in 32 files, 18,896,180,582 compressed bytes (geometry 15.9 GB). A count of the `subtype` column gives 222,987 quarry and 58,082 landfill rows. They are spread through every row group, so the read takes most of the geometry column. With 74,548 Tang and 74,726 Xu polygons the seed is about 430,000 rows. Tang and Xu polygons centre in 225 10° blocks; quarries reach more. Reading Overture costs this project nothing. Storage is $0.023 per GB a month.

| Step | Work | Machine and time | Compute | Stored | Storage a month |
| --- | --- | --- | --- | --- | --- |
| Seed (task 02) | DuckDB reads `base/land_use` once, 18.9 GB, keeps the quarry and landfill polygons, and adds Tang and Xu from `data/mines/` with each row's `since`, as GeoParquet by 10° block | spot `e2-standard-4`, 1–2 task-hours | about $0.08–0.15 | 0.2–0.3 GB (365–610 bytes a row in the windows), and Xu's year table | about $0.01 |
| Sprout (task 02) | burn `sources` (six passes) and `since` per 10° block, with a VRT and STAC | spot `e2-highmem-2`, 5–10 task-hours | about $0.25–0.50 | 1.2–1.8 GB | about $0.03–0.04 |
| Tiles (task 03) | one Tippecanoe run over the seed for `mines.pmtiles` | the laptop, or one spot `e2-standard-8` for under an hour | $0 or about $0.10 | 0.15–0.3 GB | under $0.01 |

How the ranges were made:

- **Seed.** The Energy seed read 13.9 GB and 159 million rows in about 1.3 machine-hours; Water's `base/water` read was 28.8 GB. Land use is between them in bytes and has a third of Energy's rows. The year rule joins each Tang and OpenStreetMap footprint with the Xu polygons it meets, block by block.
- **Sprout.** As Water: a block's time is mostly its 40,000 × 40,000-cell arrays, here seven burns and two bands. The windows burned in about 1 second each; 300–450 blocks have mines. Each block COG carries about 3–4 MB of empty tiles across two bands, and the windows add 216–405 KB per 4 square degrees.
- **Tiles.** The windows store about 0.47 KB a feature (966,825 bytes for 2,043 footprints, 346,682 for 740), and the denser low zooms of the world view drop features past the tile size limit.

One-off compute is about $0.35–0.75, and storage about $0.05 a month.

## pipelines-2026-10-v1 and oil-gas-sites-2026-10-v1

`recipes/pipelines-2026-10-v1.yaml` and `recipes/oil-gas-sites-2026-10-v1.yaml` name the Oil and gas seed, two sprouts and one vector archive: Global Energy Monitor oil and gas pipelines and LNG terminals, OGIM v3.1, and OpenStreetMap pipelines from the Energy seed. The dataset comparison, the rules and the sample figures are in [`oil_gas/README.md`](../oil_gas/README.md).

### Expected cost, written 9 December 2026 before any job

Scaled from the task 01 windows. After the recipe's rules OGIM holds 862,317 lines (2,164,724 km) in 164 10° blocks and 4,537,369 wells in 127; GEM holds 6,534 pipeline segments (1,824,999 km) and 1,273 LNG units. OpenStreetMap pipelines are read from the Energy seed, 11.6 GB in 393 blocks, in the bucket's region. About 300 blocks hold something. The densest are `50N_120W` (Alberta: 348,424 km of OGIM lines) and `30N_100W` (Texas: 1,294,194 wells). The Permian window, 82,607 km of candidate lines and 197,922 wells, took 17 s and 1.06 GB for the seed rows. Storage is $0.023 per GB a month.

| Step | Work | Machine and time | Compute | Stored | Storage a month |
| --- | --- | --- | --- | --- | --- |
| Sources (task 02) | upload the GEM files and OGIM's used layers as GeoParquet, from the laptop | the laptop | $0 | 1.0–1.5 GB | about $0.03 |
| Seed (task 02) | per 10° block with its neighbours: the candidates, the untagged rule, the merge in parallel pieces, the GEM match, and the sites, as GeoParquet | spot `e2-highmem-2`, 2–4 task-hours | about $0.10–0.20 | 0.6–1.1 GB (about 250 bytes a km of line and 18 bytes a site in the windows) | about $0.02 |
| Sprouts (task 02) | burn `pipelines` (`sources` in three passes, `since`) and `oil-gas-sites` (`kind`, `since`) per 10° block, with VRTs and STAC | spot `e2-highmem-2`, 5–9 task-hours | about $0.25–0.45 | 2–3.5 GB | about $0.05–0.08 |
| Tiles (task 03) | three Tippecanoe runs over the seed and a tile-join for `oil-gas.pmtiles` | one spot `e2-standard-8` for about an hour, on the places Tippecanoe image | about $0.10 | 0.4–1.0 GB | about $0.01–0.02 |

How the ranges were made:

- **Seed.** The Alberta block has about 4.2 times the Permian window's OGIM length, so it takes 1–3 minutes and 4–6 GB; most blocks hold a few GEM and OpenStreetMap lines and take seconds. A block reads its neighbours' rows within 5 km for the untagged rule and 500 m for the merge.
- **Sprouts.** As Mines: a block's time is mostly its 40,000 × 40,000-cell arrays, here six burns across two sprouts. Each block COG carries 3–4 MB of empty tiles; the windows add 0.7–3.5 MB per 4 square degrees.
- **Tiles.** The Permian window stores about 90 bytes a feature across zooms (21,865,640 bytes for 243,627 features). The world has about 5.7 million features: 4.5 million wells, about 1 million kept lines, 170,000 sites. Low zooms drop features past each layer's tile size share.

One-off compute is about $0.45–0.75, and storage about $0.10–0.15 a month.

## dam-records-v1

`recipes/dam-records-v1.yaml` names one record per dam, reservoir first, with its year, the year's source and the barrier class. It reads the dams of `dams-2026-10-v3` and the free year sources. The sample, the rules and the checks are in [`dams/README.md`](../dams/README.md).

### Expected cost, written 12 December 2026 before any job

Scaled from the task 01 sample. The South Africa blocks (26,642 dams) ran the id, point and barrier rules in seconds on the laptop; the world has about 1.1 million dams. Storage is $0.023 per GB a month.

| Step | Work | Machine and time | Compute | Stored | Storage a month |
| --- | --- | --- | --- | --- | --- |
| Records (task 02) | `dam_id`, one point and the barrier per 10° block from the v3 seed, then the Wikidata and register matches (South Africa, the United States, Norway: 160 MB of downloads) and the year order | spot `e2-standard-4`, 1–2 task-hours | about $0.05–0.10 | 0.1–0.3 GB | under $0.01 |
| Load (task 02) | about 100,000 rows (60,000–200,000) into the hosted `dams` table, after approval | the laptop | $0 | about 50 MB of the database's 4.1 GB | no change to the plan |
| Tiles v4 (task 02) | the slim shapes and one point per dam, one Tippecanoe run, as v3 | one spot `e2-standard-8`, about 40 minutes | about $0.07–0.21 | 1.5–4 GB | about $0.04–0.09 |
| Global Surface Water, deferred on 14 December 2026, JRC tiles | download the about 350 tiles that hold dams for 38 years (about 13,000 tiles, 170 GB), count cells per reservoir, delete the tiles | 4–8 spot `e2-small` downloading in parallel for 3–6 days, then about 1 task-hour to count | about $3–8, mostly machine-hours waiting on the JRC server; download into Google Cloud is free | the first-year table, under 0.1 GB | under $0.01 |
| Global Surface Water, deferred, Earth Engine | count cells per reservoir in `JRC/GSW1_4/YearlyHistory`, exported as a table | Earth Engine, hours | none for noncommercial use; needs a project registered for Earth Engine | under 0.1 GB | under $0.01 |

How the ranges were made:

- **Records.** The South Africa blocks have 2.4% of the world's dams and took seconds; the global run reads the v3 seed (3–10 GB) once and the 34 MB Wikidata extract.
- **Tiles.** The v3 water tiles ran in about 40 minutes for $0.07–0.21; v4 drops the copied attributes and adds one point per dam.
- **Global Surface Water.** The Kruger window took 2 hours 6 minutes for 38 tiles of about 13 MB, about 65 KB a second. The time is the JRC server, so parallel downloads only help if it allows them.

One-off compute for task 02 is about $0.12–0.31.

### Revised cost, written 15 December 2026 after the pilots

The six South Africa blocks hold 26,644 dams, 2.4% of the world's. The records pilot ran in 85 s on a spot `e2-standard-4` (77 s of blocks and fetch, peak 1.4 GB). The tiles pilot ran in 31 s on a spot `e2-standard-8`, for a 16 MB archive. The three pilot jobs, two of which failed in seconds, cost under $0.01.

| Step | Scaled from the pilot | Machine and time | Compute | Stored | Storage a month |
| --- | --- | --- | --- | --- | --- |
| Records | 342 blocks in 20 tasks, 5–23 a task. The pilot's 77 s × 41, more where streams are denser, plus about 1 minute to start each task | spot `e2-standard-4`, 1–2.5 task-hours, about 10–20 minutes of wall time | about $0.07–0.18 | under 0.1 GB of records; the block shapes go to scratch | under $0.01 |
| Load | the pilot's 3,141 rows × 41 is about 130,000 rows; the pilot took 1.0 MB of table, so about 40–60 MB | the laptop | $0 | in the database's 4.1 GB | no change to the plan |
| Tiles v4 | the pilot's 16 s of read and Tippecanoe × 41, with the low zooms dropping more | one spot `e2-standard-8`, 15–40 minutes | about $0.04–0.10 | 0.5–1.5 GB, against 1.5–4 GB before | about $0.01–0.03 |

One-off compute for task 02 is now about $0.11–0.28, against $0.12–0.31 before. Global Surface Water, if it comes back from Deferred, is about $3–8 through the JRC tiles, or nothing through Earth Engine once a project is registered.

### Actual cost, 15 December 2026

From machine time at the rates of the Water runs, not from the bill.

| Step | Machine time | Compute | Stored | Storage a month |
| --- | --- | --- | --- | --- |
| Records | 2.07 task-hours of work on spot `e2-standard-4`, plus start-up | about $0.15 | 80,709,912 bytes | under $0.01 |
| Load | the laptop | $0 | 49,332,224 bytes in the database | no change to the plan |
| Tiles v4, deleted the same day | 0.28 hours on one spot `e2-standard-8` | about $0.04 | none | $0 |
| Tiles v5 | 0.29 hours on one spot `e2-standard-8` | about $0.04 | 859,020,710 bytes | about $0.02 |

With the pilots, one-off compute for task 02 was about $0.24.

### Task 03b, expected cost, written 16 December 2026 after the pilot

The pilot cost about $0.035 (29.6 minutes on a spot `e2-standard-4`). The full records job does the same work as task 02's, and the tiles job is unchanged.

| Step | Machine time | Compute | Storage a month |
| --- | --- | --- | --- |
| Records v2, with the block shapes kept | about 2.1 task-hours on spot `e2-standard-4` | about $0.15 | about $0.02 |
| Load | the laptop | $0 | no change to the plan |
| Tiles v6 | about 0.3 hours on one spot `e2-standard-8` | about $0.04 | about $0.02 |

Actual, 16 December 2026, from machine time at the rates above: records v2 about $0.15 (`992727530` bytes kept, about $0.02 a month), tiles v6 about $0.04 (859,051,528 bytes, about $0.02 a month), the pilot about $0.035.
