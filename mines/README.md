# Mines

The Mines layer's seed, sprout and archive: `mines`, the land that mines and quarries have dug, dumped on or built over. The recipe is `cookbook/recipes/mines-2026-10-v1.yaml`, and `mines/rules.py` reads it. The parcel is Mines in naturewatch-app. Task 01 compared the sources and built a sample on the laptop for two windows.

## Run

```
python mines/seed.py sources         # each downloaded dataset as GeoParquet in EPSG:4326: data/mines/sources/
python mines/seed.py facts           # data/mines/facts.json
python mines/seed.py windows         # each dataset cut to each window, Xu joined to its year table
python mines/seed.py landuse         # Overture base/land_use in each window
python mines/seed.py landuse-counts  # data/mines/landuse-{classes,tags}.csv
python mines/compare.py window mpumalanga     # areas by source and overlap on the sprout grid
python mines/render.py check mpumalanga --bbox 29.12 -26.07 29.22 -26.01 --zoom 14   # every source over imagery
python mines/sprout.py features mpumalanga && python mines/sprout.py window mpumalanga  # seed rows and sprout
python mines/tiles.py mpumalanga                                                         # data/mines/tiles/mines-mpumalanga.pmtiles
python mines/render.py sample mpumalanga --zoom 8 [--year 1995]                          # the archive at a zoom
python -m pytest mines        # in its own session: energy/, water/ and mines/ each have a rules.py
```

Use the analysis venv (`.venv/bin/python`), which has DuckDB and GDAL. Imagery is Esri World Imagery, cached in `data/mines/imagery/`. The datasets are downloaded once:

- Maus: `https://download.pangaea.de/dataset/942325/files/global_mining_polygons_v2.gpkg` to `data/mines/maus/`.
- Tang and Werner: the eight `74548_projected polygons.*` files of Zenodo record 7894216 to `data/mines/tang/`.
- Xu: `Global_mine_polygons_74726_version3.zip` of Zenodo record 22922125, unzipped in `data/mines/xu/`.

## Windows

`boxes.yaml` names two 2° windows: `mpumalanga` (28.5–30.5°E, 27–25°S: the eMalahleni, Middelburg, Kriel and Secunda coalfields, with power-station ash dumps) and `katanga` (25–27°E, 12–10°S: Kolwezi, Mutanda and Likasi, copper and cobalt with artisanal digging).

## Datasets

| | Maus et al. version 2 | Tang and Werner | Xu et al. version 3 |
| --- | --- | --- | --- |
| Published | 14 March 2022, PANGAEA `10.1594/PANGAEA.942325` | 26 April 2023, Zenodo `10.5281/zenodo.7894216` (one version) | 23 September 2026, Zenodo `10.5281/zenodo.22922125` (all versions `17085098`) |
| Licence | CC BY-SA 4.0 | CC BY 4.0 | CC BY 4.0 |
| Polygons | 44,929 | 74,548 | 74,726 |
| Area (spheroid) | 101,524 km² | 65,588 km² | 82,528 km² |
| Imagery | Sentinel-2 2019 mosaic, within 10 km of 34,820 S&P mine points | high-resolution imagery, about 2019 | the union of earlier mine outlines around 2020, less stable green land |
| Download | 24.7 MB GeoPackage, WGS84 | 319 MB shapefile, EASE-Grid equal area, 3D | 89 MB zip: shapefile in WGS84 and a year table |
| Fields | country, area | `Name`, but every value is a digitising placeholder ("Placemark", 未命名多边形 "untitled polygon", digits): no attributes | status (1 active, 0 stable, −1 closed), NDVI, bare-surface and night-light trends, country, area; the table adds damaged and reclaimed km² per polygon for 1985–1990, 1991–1995, 1996–2000 and each year 2001–2022 |

None has a commodity or a mine name. Xu's `Hectare` is null for 1,913 polygons after conversion (GDAL cannot fit some values in the field's declared width); its `Ha_erased` and the table's area are complete.

## OpenStreetMap

Overture `base/land_use` holds one mining class, `resource_extraction` / `quarry` (OpenStreetMap `landuse=quarry`, which mappers use for open-pit mines as well as quarries). Mine waste is mapped as `landfill` / `landfill`. In the windows:

| Window | Class | Rows | km² | Named | `resource` | `operator` |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| mpumalanga | quarry | 577 | 696.0 | 87 | 6 | 3 |
| mpumalanga | landfill | 518 | 144.9 | 103 | 1 | 4 |
| katanga | quarry | 168 | 95.4 | 59 | 41 | 37 |
| katanga | landfill | 248 | 96.4 | 80 | 0 | 35 |

Named landfills here are almost all mine waste (waste rock dumps, coal discard, tailings and slimes dams, stockpiles) or power-station ash dumps; `landfill:waste` is set on 73 of 766 (tailings 55, ash 7, overburden 6, mining waste 3, rock 2). `mines/rules.py` groups them by tag and name into quarry, mine waste, ash and other landfill.

Globally the release holds 222,987 quarry, 58,082 landfill, 76,532 logging, 21,311 salt pond and 627 peat-cutting rows, of 56,446,032 land-use rows in 32 files (18.9 GB; geometry 15.9 GB). Reading the `subtype` column for the count took 40 s. The rows are spread through every row group, so a global read of the kept classes reads nearly all of the geometry column, about 16 GB.

## Compared

Areas on the sprout grid (0.00025°, cells whose centre a polygon holds), in km²:

| | mpumalanga | katanga |
| --- | ---: | ---: |
| Maus | 1,023.0 | 253.4 |
| Tang | 896.3 | 183.3 |
| Xu | 1,101.2 | 250.3 |
| OSM quarry | 689.7 | 95.8 |
| OSM mine waste | 57.3 | 72.6 |
| OSM ash | 37.9 | 0 |
| OSM other landfill | 48.0 | 23.0 |
| All three satellite sets | 658.3 | 151.7 |
| Any satellite set | 1,220.2 | 281.8 |
| OSM quarry or mine waste, no satellite set | 209.1 | 59.7 |
| Satellite and OSM quarry or mine waste | 1,429.3 | 341.5 |
| Tang and OSM quarry or mine waste | 1,172.7 | 260.0 |
| … Xu adds | 218.1 | 62.4 |
| … Maus adds | 252.7 | 80.3 |
| Every source but Maus | 1,390.9 | 322.4 |

Xu is close to Maus ∪ Tang with stable green land cut out: 99.5% of its area lies under one of them. But it is not a superset. In Mpumalanga 15 Maus polygons (47.2 km²) and 16 Tang polygons (19.3 km²) touch no Xu polygon, among them working pits near Kriel (29.12–29.22°E, 26.07–26.01°S).

Seen against imagery:

- **Maus and Xu draw whole concessions** at some mines: at Mutanda both take in the forest between pits and dumps; near Kriel a Maus polygon crosses farmland. Most of the 38.4 km² only Maus draws in Mpumalanga is such outline.
- **Tang is the tightest**, around pits, dumps and plant.
- **OpenStreetMap is current.** East of Kolwezi (25.94–26.05°E) a set of new pits, waste dumps and a tailings dam is mapped only in OpenStreetMap; west of eMalahleni (28.76–28.83°E) working coal pits are in no satellite set. Its quarry class also holds lease outlines (one of 39.1 km² near 29.65°E, 25.98°S, half grassland) and pits mapped as rehabilitated, now grass ("Wolvekrans Open Pit (Rehabilitated)", 6.6 km²). Of 577 quarries in Mpumalanga, 226 (93.1 km²) touch no Xu polygon; their median size is 0.11 km².

## Xu's years

The years are per polygon, not per cell: a 28 km² polygon has one series, so the map could show when a mine polygon was first disturbed, not how it grew. Using the first period that holds 10% of a polygon's damaged area:

- Mutanda (production from 2010): damage starts in 2007–2008 and peaks in 2015. The Kusile ash dump (Kusile built from 2008): 2008. Middelburg Colliery (open since the 1980s): damage in every period from 1985–1990.
- 159 of the 396 Mpumalanga polygons with damage start in 1996–2000, more than any other period; the five-year periods before 2001 read as "by then" rather than a start year.
- Xu's status is unreliable: Isibonelo Colliery and the Kusile ash dump are −1 (closed), though both work.
- Features from Tang and OpenStreetMap have no years.

## Decisions

Made by the user on 5 December 2026, after the comparison above:

- **Sources: Tang and Werner, Xu et al. and OpenStreetMap.** Maus et al. is left out: it adds little the others miss, mostly concession outlines, and its CC BY-SA licence would sit beside ODbL in one sprout. The sprout records which sources cover each cell, so the sandbox can weight cells only Xu draws apart. A known loss: at Kriel (29.16–29.20°E, 26.02°S) the north benches of a working pit are drawn only by Maus.
- **Every OpenStreetMap quarry and landfill**, with its group (quarry, mine waste, ash, other landfill) kept in the seed and the sprout.
- **A year selector on the map**, from Xu's years.

## Sample

`mines/sprout.py` and `mines/tiles.py` build the window seed rows, sprout and archive. The rules are in their docstrings: a row's `since` is the first period holding 10% of a Xu polygon's damaged area (1985–1990 read as 1990, and so on), and a Tang or OpenStreetMap footprint takes the earliest `since` of the Xu polygons it meets.

| | mpumalanga | katanga |
| --- | ---: | ---: |
| Seed rows: Tang / Xu / OSM quarry / mine waste / ash / other landfill | 511 / 437 / 577 / 90 / 21 / 407 | 191 / 133 / 168 / 111 / 0 / 137 |
| Rows with a `since` | 1,582 of 2,043 | 527 of 740 |
| Sprout cells (mine) | 2,030,418 | 439,419 |
| Sprout cells with a year | 1,868,998 | 370,695 |
| Sprout COG (2 bands) | 404,683 B | 215,749 B |
| Sprout wall time, peak memory | 1.1 s, 714 MB | 0.9 s, 694 MB |
| Archive (z2–13, dots to z7) | 966,825 B | 346,682 B |
| Largest tile | 26,937 B (z9) | 10,552 B (z8) |
| Archive wall time, peak memory | 1.2 s, 96 MB | 0.6 s, 89 MB |

Renders are in `data/mines/renders/`: `sample-<window>-z{4,8,13}.png`, and `sample-<window>-z8-<year>.png` with the year filter.

## Task 02

The seed and the sprout run as Batch jobs from `mines/batch.py`; its docstring has the commands. Tang and dated Xu were written whole on the laptop (`python mines/seed.py satellite --upload`) to `gs://nature-watch-bucket/seeds/mines/2026-10/v1/sources/`: `tang.parquet` 124,232,036 bytes, 74,548 rows; `xu.parquet` 33,357,095 bytes, 74,726 rows, 63,382 dated. The land-use footers are in `data/mines/footers-land-use.json` (242 blocks).

### Jobs

| Job | What | Output | Status / cancel |
| --- | --- | --- | --- |
| `mines-2026-10-seed-pilot-20s-020e-30s-020e-202612051417` | seed pilot, 20S_020E and 30S_020E | `gs://nature-watch-bucket/seeds/mines/2026-10/v1/` | `gcloud batch jobs describe <job> --location=europe-west1 --project=nature-watch-387210`; cancel with `gcloud batch jobs delete <job> ...` |
| `mines-2026-10-sprout-pilot-20s-020e-30s-020e-202612051420` | sprout pilot, 20S_020E and 30S_020E | `gs://nature-watch-bucket/scratch/mines/pilot/` | as above |
| `mines-2026-10-seed-202612051439` | seed, 648 blocks in 20 tasks, spot `e2-standard-4` | `gs://nature-watch-bucket/seeds/mines/2026-10/v1/` | as above |
| `mines-2026-10-sprout-202612051449` | sprout, 648 blocks in 20 tasks, spot `e2-highmem-2` | `gs://nature-watch-bucket/sprouts/mines/2026-10/v1/blocks/` | as above |

### Pilot, 5 December 2026

| Block | Seed rows (dated) | Seed bytes | Seed time, peak | Sprout features | Marked cells (dated) | COG bytes | Sprout time, peak |
| --- | ---: | ---: | --- | ---: | ---: | ---: | --- |
| 20S_020E | 2,216 (1,583) | 1,294,890 | 8.2 s, 1.04 GB | 2,222 | 1,467,642 (1,322,060) | 3,730,903 | 59.7 s, 8.50 GB |
| 30S_020E | 7,401 (4,796) | 2,986,730 | 11.6 s, 1.05 GB | 7,405 | 5,808,144 (5,163,943) | 4,256,547 | 59.3 s, 8.50 GB |

The seed job ran 23 s of tasks (67 s with start-up), the sprout job 68 s (133 s). The two blocks read 102 MB of land use (19 row groups).

**Window check.** Katanga, wholly in 20S_020E, matches task 01 cell for cell: 439,419 marked cells, 370,695 dated, every `sources` and `since` value the same. Mpumalanga west of 30°E (in 30S_020E): 1,878,678 cells against task 01's 1,879,695; 1,848 cells differ, all between 29.992 and 30°E. They belong to six footprints centred east of 30°E, in 30S_030E, which the pilot did not seed; the full run reads every neighbour.

**Revised estimate.** Seed: about 0.2 s a MB of land use read, so the 18.9 GB is about one task-hour, plus the densest European blocks (5.5 million rows) and 648 block starts: 1–2 task-hours of spot `e2-standard-4`, about $0.08–0.15. Sprout: about 60 s a block with features in reach, 400–500 such blocks, so 7–9 task-hours of spot `e2-highmem-2` at 8.5 GB peak, about $0.35–0.45, and 3.7–4.3 MB a block, 1.5–2.2 GB stored (about $0.04–0.05 a month). One-off about $0.45–0.60, within the task 01 estimate of $0.35–0.75.

### Run record, 5 December 2026

| | Seed | Sprout |
| --- | --- | --- |
| Job | `mines-2026-10-seed-202612051439` | `mines-2026-10-sprout-202612051449` |
| Tasks | 20 on spot `e2-standard-4`, all succeeded | 20 on spot `e2-highmem-2`, 100 GB `pd-standard`, all succeeded |
| Wall time | 7 min 21 s (14:40–14:48 UTC) | 43 min 49 s (14:50–15:34 UTC) |
| Task-hours | 0.67 (2,171 s of block work) | 4.67 (16,611 s of block work, 95 s of seed fetches) |
| Peak memory | 2.99 GB | 8.67 GB |
| Blocks with data | 297 of 648 | 297 of 648 |
| Output | 430,343 rows, 144,930 dated; 270,871,867 bytes of blocks; 428,614,531 bytes with `sources/` and records | 431,041 features burned (neighbours read twice), 228,242,630 marked cells, 159,868,869 dated; 1,073,868,601 bytes of COGs; 1,074,433,040 bytes with the VRT and STAC files |

Rows by source and kind: OSM quarry 222,987, Xu 74,726, Tang 74,548, OSM other landfill 56,307, OSM mine waste 1,626, OSM ash 149. The quarry and landfill totals equal the release's class counts in task 01, so every polygon was kept.

The sprout is `gs://nature-watch-bucket/sprouts/mines/2026-10/v1/`: COGs under `blocks/`, `mines-2026-10.vrt` with bands `sources` and `since` and no nodata, `collection.json` and `mines-2026-10-v1.json`. Not registered in `sprouts`.

**Cost.** At spot prices of about $0.07 an hour for `e2-standard-4` and $0.045 for `e2-highmem-2`: seed about $0.05, sprout about $0.21 and about $0.01 of disk, pilots under $0.01. About $0.27 in all, under the revised estimate of $0.45–0.60: the sprout's empty and sparse blocks finished faster than the pilot's full ones. Storage: 0.43 GB of seed and 1.07 GB of sprout, about $0.035 a month.

**Check.** Cut from the global blocks, Katanga matches task 01 cell for cell (439,419 marked, 370,695 dated) and in its seed rows by source and kind. Mpumalanga matches in every `sources` value (2,030,418 cells) and in its seed rows, except that 7 cells are dated 1990 that task 01 left undated: one mine-waste footprint and one Tang footprint meet a Xu polygon outside the window, which task 01 did not read. The pilot's scratch objects are deleted.

## Task 03

`mines/batch.py submit tiles` builds `mines.pmtiles` from the seed blocks as one task on the places Tippecanoe image (spot `e2-standard-8`). It loads the seed rows (for a pilot, its blocks and their neighbours), merges overlapping footprints as the recipe's `tiles.merge` block says (`mines/tiles.py`), writes each cluster's features from its home block, then runs Tippecanoe once with the recipe's zooms and flags. The overlap test joins bounding boxes first: DuckDB 2.0 runs `ST_Intersects` in a join as a nested loop, 123 s for the 18,085 rows around the pilot blocks against 0.1 s. A full run refuses to overwrite the archive or to publish one that Tippecanoe extended past zoom 13; it sets `Cache-Control: public, max-age=31536000, immutable` and runs a Range check (`roads/batch.py publish_vector`, shared with Water).

### Jobs

| Job | What | Output | Status / cancel |
| --- | --- | --- | --- |
| `mines-2026-10-tiles-pilot-20s-020e-30s-020e-202612051828` | tiles pilot, 20S_020E and 30S_020E, one feature per footprint | `gs://nature-watch-bucket/scratch/mines/tiles/pilot/mines-20S_020E-30S_020E.pmtiles` | `gcloud batch jobs describe <job> --location=europe-west1 --project=nature-watch-387210`; cancel with `gcloud batch jobs delete <job> ...` |
| `mines-2026-10-tiles-pilot-20s-020e-30s-020e-202612061426` | tiles pilot again, merged (replaces the first pilot's archive) | as above | as above |
| `mines-2026-10-tiles-202612061705` | full tiles, 297 blocks, submitted 6 December 2026 | `gs://nature-watch-tiles/mines/2026-10/v1/mines.pmtiles`, config `data/mines/batch/mines-2026-10-tiles-202612061705.json` | as above |

### Run, 6 December 2026

Batch job `mines-2026-10-tiles-202612061705`, one spot `e2-standard-8` task: 297 seed blocks, 430,343 footprints in 332,117 clusters and 350,368 parts, 1,032,853 features. The footprints add up to 213,985.5 km² and their merged outlines to 133,716.7 km². `gs://nature-watch-tiles/mines/2026-10/v1/mines.pmtiles`, 180,937,930 bytes, zooms 2–13 with nothing past 13. Fetch 40 s, merge 171 s (clustering 7 s), Tippecanoe 131 s; 349 s of task work (6 minutes run), peak 2.67 GB.

| Zoom | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Tiles | 13 | 39 | 118 | 331 | 984 | 2,879 | 7,982 | 20,747 | 47,619 | 94,107 | 160,597 | 252,799 |
| Bytes | 1,026,159 | 1,234,805 | 1,402,259 | 1,578,071 | 1,795,518 | 2,144,417 | 6,466,830 | 10,105,108 | 20,970,430 | 30,121,423 | 42,615,331 | 60,354,203 |
| Largest tile (bytes) | 405,532 | 283,871 | 170,015 | 65,897 | 29,574 | 13,449 | 30,371 | 25,964 | 28,098 | 15,276 | 11,680 | 7,529 |

Tippecanoe dropped no feature at any zoom. Its metadata `strategies` record only tiny polygons gathered into small squares at zooms 8–13: 73,421 at 8, then 38,717, 22,769, 14,018, 8,262 and 4,815 at 13. The largest tile, at zoom 2, is under Mapbox's 500 KB limit.

**Check.** A Range request answers 206 with the immutable cache header, and a GET with `Origin: http://localhost:5173` returns `Access-Control-Allow-Origin`. The metadata names the three sources' attribution and the `mines` layer. The zoom 13 parts, read from the published archive and rasterised on the sprout grid as in the pilot:

| Window | Sprout cells | Tile cells | In both | Only one | Year differs | A sprout bit missing from the part |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Katanga (0.05° in) | 430,724 | 430,633 | 430,292 | 773 (771 on an outline) | 2 | 15 |
| Mpumalanga west of 29.95°E | 1,801,001 | 1,800,940 | 1,800,280 | 1,381 (1,374 on an outline) | 24 | 42 |

Every year and sources difference is on a boundary between two parts, as in the pilot. The user looked at the published archive in `mines/preview.py --remote` over Katanga, Mpumalanga and the Rhineland. The pilot and job scratch are deleted.

**Cost.** About 0.1 hours of spot `e2-standard-8` at about $0.08 an hour with its disk: about $0.01, under the revised estimate of $0.02–0.05 and the task 01 estimate of about $0.10. The pilots cost under $0.01 together. Storage: 0.18 GB, under $0.01 a month.

### Merged pilot, 6 December 2026

`20S_020E` and `30S_020E`, read with their ten neighbours (18,085 rows). The clusters homed in the two blocks hold 9,623 footprints, 6 more than the blocks' own 9,617 rows: footprints across a block edge that join a cluster centred inside. 4,710 clusters, 5,949 parts, 16,608 features. The footprints add up to 9,838.0 km² and their merged outlines to 5,125.7 km². 3,307,822 bytes, zooms 2–13 with nothing past 13. Fetch 1.6 s, merge 6.8 s (clustering 1.5 s), Tippecanoe 2.4 s; 11.2 s of task work (24 s run), peak 0.41 GB.

| Zoom | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Tiles | 1 | 1 | 4 | 6 | 15 | 36 | 105 | 273 | 577 | 1,053 | 1,878 | 3,355 |
| Largest tile (bytes) | 17,303 | 19,454 | 15,220 | 16,471 | 6,773 | 5,928 | 19,325 | 17,552 | 11,253 | 5,566 | 3,011 | 2,299 |

**Kinds.** Drawn area against what each kind's own footprints cover, in km²: mine waste 635.3 of 635.3, ash 57.4 of 57.4, mine 3,769.5 of 4,380.6, quarry 593.1 of 1,669.7, landfill 70.4 of 238.5. A dump or ash dam is always its own part; a quarry or landfill inside a satellite mine outline is drawn as mine, as `kind_order` says. Dots: 2,043 mine, 1,715 quarry, 654 landfill, 273 mine waste, 25 ash. The longest card field is 243 characters (the 14 names at Tenke Fungurume).

**Sprout check.** The zoom 13 parts, rasterised on the sprout grid by cell centre, against the sprout blocks:

| Window | Sprout cells | Tile cells | In both | Only one | Year differs | A sprout bit missing from the part |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Katanga (0.05° in) | 430,724 | 430,650 | 430,298 | 778 (776 on an outline) | 1 | 15 |
| Mpumalanga west of 29.95°E | 1,801,001 | 1,800,973 | 1,800,292 | 1,390 (1,382 on an outline) | 21 | 42 |

Every year and sources difference is on a boundary between two parts, where the tiles are simplified (`--simplification=4`, about 5 m at zoom 13) and the sprout tests 28 m cell centres. Renders over imagery are in `data/mines/renders/merged-*.png` (not committed): at Kolwezi and eMalahleni the dumps stand out from the pits around them.

**Revised estimate.** The world has 45 times the pilot's home footprints: about 5–10 minutes to load and cluster the 430,343 rows and write the parts, and 5–15 minutes of Tippecanoe. One spot `e2-standard-8` task for 15–30 minutes, about $0.02–0.05 with its disk. At 344 bytes a footprint the archive is about 0.15 GB, less where low zooms drop dots: 0.1–0.2 GB, under $0.01 a month.

### First pilot, 5 December 2026, one feature per footprint

Superseded by the merge. `20S_020E` and `30S_020E`: 9,617 seed rows, 28,851 features, 4,483,331 bytes, zooms 2–13 with nothing past 13. Features read in 3.7 s, Tippecanoe 2.8 s, 7.2 s of task work (19 s run, 85 s with start-up), peak 0.34 GB.

| Zoom | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Tiles | 1 | 1 | 4 | 6 | 15 | 36 | 105 | 273 | 577 | 1,053 | 1,878 | 3,355 |
| Largest tile (bytes) | 28,815 | 32,908 | 26,681 | 29,626 | 12,427 | 11,347 | 27,837 | 26,937 | 20,120 | 9,172 | 4,526 | 3,189 |

**Window check.** Inside the windows (0.05° in from the edge), the distinct feature properties equal the task 01 window archive's: Katanga 697 at zoom 13, 696 at zoom 10 and 89 dots at zoom 7; Mpumalanga west of 29.9°E (the part in `30S_020E`) 1,389 at zooms 13 and 10. Renders over imagery at zoom 8 (also with `--year 2000`) and 13 of Katanga, Kolwezi, Mpumalanga and eMalahleni are in `data/mines/renders/pilot-*.png` (not committed).

**Revised estimate.** The world has 45 times the pilot's rows: about 1.3 million features, 3–5 minutes to fetch and write them, and 5–25 minutes of Tippecanoe, where Europe's dense quarries make it drop dots at the low zooms. One spot `e2-standard-8` task for 10–35 minutes, about $0.02–0.05 with its disk, under the task 01 estimate of about $0.10. At 466 bytes a row the archive is about 0.2 GB, less where low zooms drop dots: 0.15–0.25 GB, under $0.01 a month.
