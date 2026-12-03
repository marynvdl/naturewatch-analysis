# Water

The Water layer's two sprouts and one archive: `dams` (dams and reservoirs) and `water-works` (canals, weirs, water pipelines and wastewater ponds). The recipes are `cookbook/recipes/dams-2026-10-v1.yaml` and `water-works-2026-10-v1.yaml`. The parcel is Water in naturewatch-app.

Task 01 ran these on the laptop for two windows. The user approved the classes and card attributes, and that every OpenStreetMap dam and reservoir is kept with no size floor, on 2 December 2026. The tile settings were approved the same day, after the sample.

## Run

```
gcloud storage cp gs://nature-watch-bucket/seeds/infrastructure/overture/2026-10-21.0/{30S_020E,40S_020E,10N_100E,20N_100E}.parquet data/water/seed-blocks/
python water/seed.py infra          # water and utility rows of those blocks in each window
python water/seed.py basewater      # Overture base/water in each window
python water/seed.py landuse        # Overture base/land_use in each window (the treatment-plant check)
python water/seed.py gdw            # Global Dam Watch in each window, from data/water/gdw/GDW_v1_0.gdb
python water/seed.py schema         # data/water/schema-classes.csv and schema-tags.csv
python water/sprout.py features orange && python water/sprout.py window orange
python water/tiles.py orange        # data/water/tiles/water-orange.pmtiles
python water/render.py check orange --bbox 25.44 -30.66 25.58 -30.58 --zoom 14   # both sources over imagery
python water/render.py sample orange --zoom 8 --scale 2                          # the archive at a zoom
python -m pytest water
```

Global Dam Watch v1.0 is downloaded once from figshare (`GDW_v1_0_gdb.zip`, 57,476,758 bytes, and `GDW_TechDoc_v1_0.pdf`) and unzipped in `data/water/gdw/`. Use the analysis venv (`.venv/bin/python`), which has DuckDB and GDAL. Imagery is Esri World Imagery, cached in `data/water/imagery/`.

## Windows

`boxes.yaml` names two 2° windows: `orange` (24.5–26.5°E, 31–29°S: Gariep and Vanderkloof dams, the Orange-Riet irrigation canals and Karoo farm dams) and `laos` (103.5–105.5°E, 17.3–19.3°N: Nam Theun 2, Nam Gnouang, Nam Ngiep I and Nam Theun I, with north-east Thailand and a strip of Vietnam). Nam Ngum, named in the task, is 1.5° west of Nam Theun 2, so it is not in the window.

## Dam datasets

| | Global Dam Watch v1.0 | GRanD v1.3 | GOODD v1 |
| --- | --- | --- | --- |
| Published | 25 July 2024, figshare `10.6084/m9.figshare.25988293` | before 2024 | 2020 |
| Licence | CC BY 4.0 (figshare record) | not stated on its page | not stated on its page |
| Dams | 41,145 points | 7,320 | 38,660 |
| Reservoirs | 35,295 polygons | yes | none |
| Card fields | name, reservoir, river, country, year, height, length, area, capacity, power, main use, and more | | |

Global Dam Watch is used. It holds GRanD's final update and 25,931 of GOODD's dams, and Global Dam Watch says both are no longer updated outside it, so neither was downloaded on its own. A missing number is `-99`. Names are those of the source, so Gariep is "Hendrik Verwoerd" and Vanderkloof "P.K. le Roux"; a matched OpenStreetMap name goes first on the card.

## What the windows hold

Rows by theme and class are in `data/water/schema-classes.csv` and `schema-tags.csv` (not committed).

| | Orange | Laos |
| --- | --- | --- |
| Energy seed `water` | 198 dam lines, 22 dam polygons, 97 weir lines, 5 fountains | 199 dam lines, 85 dam polygons, 25 weirs, 9 breakwaters, 15 fountains and drinking water |
| Energy seed `utility` | 16 pipelines, 25 covered reservoirs, 17 water towers, 65 silos, 20 tanks | 7 pipelines, 7 water towers, 1 tank |
| Pipelines by `substance` and `location` | 6 water underground (90.9 km), 2 water overground, 8 untagged | 4 water underground (8.9 km), 3 untagged |
| `base/water` reservoirs | 328 reservoir, 6 basin polygons (476 km²) | 1,699 reservoir, 8 basin polygons (789 km²) |
| `base/water` canals | 432 canal (730 km), 266 ditch, 69 drain | 92 canal (227 km), 189 ditch, 85 drain |
| `base/water` wastewater | 7 `wastewater/sewage`, 36 `water/wastewater` polygons (24 ha) | none |
| Land use | no treatment plant or pumping station class | none |

Canals and reservoirs are in Overture `base/water`, not in infrastructure, so Water needs a seed of that theme. No treatment plant or pumping station is in infrastructure, land use or the tags of either (a search of the raw tags for wastewater, sewage, pumping and treatment found none); wastewater ponds stand in for treatment works, and plants stay in the parcel's Deferred list.

## Dams compared

An OpenStreetMap dam within 0.01° (about 1 km) of a Global Dam Watch dam, or 0.002° of its reservoir, is matched.

| | Orange | Laos |
| --- | --- | --- |
| Global Dam Watch dams (GRanD, GOODD, other) | 41 (8, 31, 2) | 33 (5, 21, 7) |
| Global Dam Watch reservoirs | 39, 409 km² | 27, 654 km² |
| Of that, covered by OpenStreetMap water polygons | 400 km² | 585 km² |
| Global Dam Watch dams with an OpenStreetMap dam within 1 km | 14 | 15 |
| OpenStreetMap dams matched | 19 of 220 | 21 of 284 |
| Unmatched OpenStreetMap dams with no reservoir: under 50 m, 50–100 m, 100–300 m, longer | 19, 15, 48, 53 | 63, 23, 23, 8 |
| OpenStreetMap reservoirs outside Global Dam Watch: under 1 ha, 1–10 ha, 10–100 ha, over 1 km² | 119, 152, 39, 0 | 1,157, 380, 122, 23 (77 km²) |

Over imagery (`render.py check`):

- Gariep and Nam Theun 2: both sources agree on the reservoir, and the OpenStreetMap line sits on the dam wall.
- The largest Global Dam Watch dams without an OpenStreetMap dam (GOODD, 0.7 km² near 24.64°E 29.11°S; 11 km² near 103.72°E 18.31°N) are real water bodies, with outlines coarser than the imagery.
- Ngàn Trươi in Vietnam (105.44°E 18.36°N), 30 km² behind dams OpenStreetMap maps, is not in Global Dam Watch.
- Unmatched OpenStreetMap dams with no reservoir are farm dams with water behind them (26.0°E 30.03°S) and, under about 50 m, check dams or culverts on streams (104.2°E 17.37°N). The user chose to keep them all: small dams still change a stream.

## Rules

As the recipes hold them:

- **`dams`**, `kind` 1 reservoir, 2 dam. Every Global Dam Watch dam (a point) and reservoir. Every OpenStreetMap dam, line or polygon. Every OpenStreetMap reservoir or basin that does not meet a Global Dam Watch reservoir. A reservoir marks the cells whose centre it holds, a dam line every cell it touches, a dam point its own cell; the dam wins.
- **`water-works`**, `kind` 1 canal, 2 weir, 3 pipeline, 4 wastewater. Canals (`base/water` class `canal`, irrigation included; ditches and drains left out). Weirs. Pipelines whose `substance` is water, sewage, wastewater, irrigation or rainwater, buried or not; untagged pipelines are left out, since they may carry oil or gas. Wastewater ponds. The highest value wins.
- **Cards.** A Global Dam Watch dam or reservoir: name (a matched OpenStreetMap name first, the Global Dam Watch name as `alt_name`), reservoir, river, country, year, height, length, area, capacity, power, main use. An OpenStreetMap dam or reservoir: name, operator, start date, area, OpenStreetMap id. A water work: kind, name, operator, usage, location, OpenStreetMap id.

## Sample

**Sprouts** (`sprout.py window`), 8,000 × 8,000 cells a window, under a second each, peak about 1 GB:

| | Features | Marked cells | COG bytes |
| --- | --- | --- | --- |
| `dams` Orange | 616: 41 + 220 dams, 39 + 316 reservoirs | 636,130 reservoir, 3,256 dam | 121,037 |
| `dams` Laos | 2,034: 33 + 284 dams, 27 + 1,690 reservoirs | 942,856 reservoir, 3,595 dam | 201,419 |
| `water-works` Orange | 580: 432 canals, 97 weirs, 8 pipelines, 43 ponds | 30,478 canal, 521 weir, 1,742 pipeline, 358 wastewater | 113,287 |
| `water-works` Laos | 121: 92 canals, 25 weirs, 4 pipelines | 9,844 canal, 75 weir, 434 pipeline | 87,504 |

**Tiles** (`tiles.py`), one archive `water.pmtiles` with layers `dams`, `reservoirs` and `works`, zooms 2–13. Dams are dots to zoom 9, Global Dam Watch from zoom 2 and OpenStreetMap from zoom 7, then shapes with the card. Reservoirs are polygons at every zoom, works lines and ponds from zoom 6; both carry the card from zoom 10.

| | Features written | Bytes | Largest tile | Wall time | Peak memory |
| --- | --- | --- | --- | --- | --- |
| Orange | 2,374 | 437,909 | 5,985 (zoom 10) | 0.8 s | 83 MB |
| Laos | 4,292 | 813,376 | 17,403 (zoom 8) | 1.2 s | 99 MB |

Zoom 14 added a third to the bytes in a first build, with every tile under 2 KB, so the top zoom is 13 and the map overzooms. Every OpenStreetMap dam as a dot from zoom 2 covered the windows at zoom 4 and 8, which is why they start at zoom 7. Renders at zoom 4, 8 and 13–14 are in `data/water/renders/` (not committed), in placeholder blues and teals; the map colours are chosen in app task 04.

The expected global cost is in [`cookbook/README.md`](../cookbook/README.md#dams-2026-10-v1-and-water-works-2026-10-v1).

## Global runs

`water/batch.py` runs the water seed and both sprouts on Batch, on the roads and energy helpers. A sprout block reads the water seed and the Energy infrastructure seed of itself and its eight neighbours, and the whole Global Dam Watch seed. An OpenStreetMap reservoir is tested against every Global Dam Watch reservoir it meets, including those past the block edge.

```
python water/seed.py gdw-seed --upload                       # Global Dam Watch, laptop, to gs://nature-watch-bucket/seeds/dams/gdw/1.0/
python water/batch.py submit seed --pilot 10N_100E [--approved]
python water/batch.py submit sprout --pilot 10N_100E [--approved]
python water/batch.py submit seed --approved                 # every block
python water/batch.py submit sprout --approved               # once every seed block has a record
python water/batch.py collect                                # VRTs and STAC files
python water/batch.py records seed|sprout [--pilot]
```

The task 02 block code was checked on the laptop first: burned from the window files, both windows match the task 01 sprouts in every cell and in COG bytes.

## Task 02 runs (3 December 2026)

**Global Dam Watch seed.** Written on the laptop and uploaded at 06:44 UTC: `barriers.parquet` 41,145 rows, 4,353,291 bytes; `reservoirs.parquet` 35,295 rows, 74,107,700 bytes; with `record.json`.

**Seed pilot, `10N_100E`.** Submitted at 06:44 UTC as `water-2026-10-seed-pilot-10n-100e-202612030644`: one spot `e2-standard-4`, 50 GB disk. It writes `gs://nature-watch-bucket/seeds/water/overture/2026-10-21.0/10N_100E.parquet` and `.json`, as the full run would.

```bash
gcloud batch jobs describe water-2026-10-seed-pilot-10n-100e-202612030644 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete water-2026-10-seed-pilot-10n-100e-202612030644 --location=europe-west1 --project=nature-watch-387210   # cancel
```

Seed pilot result: 24 s of job, 15.3 s of query, peak 0.85 GB. 45,494 rows kept of the block's 143,768 `base/water` rows (30,008 canal, 10,705 reservoir, 4,543 basin, 238 `water/wastewater`), 24,808,754 bytes, about 545 bytes a row.

**Sprout pilot, `10N_100E`.** Submitted at 06:47 UTC as `water-2026-10-sprout-pilot-10n-100e-202612030647`: one spot `e2-highmem-2`, 100 GB `pd-standard`. Its neighbours have no water seed yet, so it reads only its own water seed block, with all nine Energy seed blocks and Global Dam Watch. It writes to `gs://nature-watch-bucket/scratch/water/pilot/`.

```bash
gcloud batch jobs describe water-2026-10-sprout-pilot-10n-100e-202612030647 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete water-2026-10-sprout-pilot-10n-100e-202612030647 --location=europe-west1 --project=nature-watch-387210   # cancel
```

Sprout pilot result: 45 s of job, 32.4 s for the block (6.4 s fetching seeds), peak 4.8 GB.

| | `dams` | `water-works` |
| --- | --- | --- |
| Features burned | 18,558 | 31,344 |
| Marked cells | 9,449,644 (9,396,127 reservoir, 53,517 dam) | 2,076,043 (2,064,400 canal, 8,273 pipeline, 2,362 weir, 1,008 wastewater) |
| COG | 2,850,168 bytes | 3,772,064 bytes |
| Burn and write | 13.3 s | 12.8 s |

**Check against task 01.** The Laos window lies wholly in `10N_100E`. Its seed rows are the task 01 rows exactly: the same 1,799 Overture ids (1,699 reservoir, 8 basin, 92 canal). Built from the seed blocks, its features are the task 01 features, with 3 more reservoirs just south of the window that the one-cell margin reads. Of the 64 million cells, `water-works` differs from task 01 in 2 canal cells and `dams` in 261 reservoir cells: 153 marked only in the pilot and 108 only in task 01, none on the window edge. Each of these cell centres lies on a reservoir edge (within 7 × 10⁻¹⁵°), since OpenStreetMap's 7-decimal coordinates fall on the cell-centre lines. GDAL settles such a tie by floating-point rounding that depends on where the burn's row chunk starts: burned on the window grid, the pilot's own features give the task 01 cells exactly. That is 0.03% of the window's reservoir cells. The rules are unchanged.

**Revised cost, from the pilots.** For approval before the full jobs. Spot prices about $0.07 an hour for `e2-standard-4` and $0.045 for `e2-highmem-2`. `base/water` has rows in 335 blocks, the densest (`40N_000E`) 3.1 million of them, 22 times the pilot's.

| Step | Work | Machine and time | Compute | Stored | Storage a month |
| --- | --- | --- | --- | --- | --- |
| Water seed | 648 blocks in 20 tasks; the pilot read 13 of the 4,480 row groups in 15 s, so about 1.5 hours of query, plus about 1 s for each empty block and start-up | spot `e2-standard-4`, 1.5–3 task-hours, about 10–20 minutes of wall time | about $0.10–0.21 | 3.5–12 GB (545 bytes a row; 10–34% of 66.8 million rows kept) | about $0.08–0.28 |
| Sprouts | 648 blocks in 20 tasks; about 543 have water in or beside them, at 30–80 s each for both layers; the rest write only a record | spot `e2-highmem-2`, 5–9 task-hours, about 30–60 minutes of wall time | about $0.23–0.41, plus about $0.03 of standard disk | 1.3–3.6 GB (each block COG carries about 1.9 MB of empty tiles) | about $0.03–0.08 |

One-off compute about $0.36–0.65, against $0.35–0.70 in the task 01 estimate. The two pilots used about 1.5 machine-minutes, under $0.01. The Global Dam Watch seed adds 78 MB, under $0.01 a month. The pilot COGs in the scratch prefix are deleted after the full run, and the full seed job skips `10N_100E`, done by the pilot.

**Seed, all blocks.** Approved by the user on 3 December 2026 with the revised cost above. Submitted at 06:55 UTC as `water-2026-10-seed-202612030655`: 20 tasks, 648 blocks (1–172 a task), spot `e2-standard-4`, 50 GB disk, up to 3 retries a task. `10N_100E` is skipped, done by the pilot.

```bash
gcloud batch jobs describe water-2026-10-seed-202612030655 --location=europe-west1 --project=nature-watch-387210
gcloud batch tasks list --job=water-2026-10-seed-202612030655 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete water-2026-10-seed-202612030655 --location=europe-west1 --project=nature-watch-387210   # cancel
```

Seed result: the job ran 9 min 45 s on 20 spot machines, 06:56–07:06 UTC, every task succeeding first time. 648 records, 295 blocks with rows. 2,102,557 rows in 1,078,986,275 bytes, 2,869 s of query in all, peak 3.3 GB. By class: 874,133 canal, 734,216 reservoir, 362,035 basin, 127,159 `water/wastewater`, 5,014 `wastewater/sewage`. That is 3.1% of the `base/water` rows, against the 10–34% assumed, so the seed is a tenth of the estimate's bytes.

**Sprouts, all blocks.** Submitted at 07:10 UTC as `water-2026-10-sprout-202612030710`, after every seed block had a record: 20 tasks, 648 blocks (26–76 a task), spot `e2-highmem-2`, 100 GB `pd-standard`, up to 3 retries a task.

```bash
gcloud batch jobs describe water-2026-10-sprout-202612030710 --location=europe-west1 --project=nature-watch-387210
gcloud batch tasks list --job=water-2026-10-sprout-202612030710 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete water-2026-10-sprout-202612030710 --location=europe-west1 --project=nature-watch-387210   # cancel
```

`python water/batch.py collect` writes the VRTs and STAC files once every block has a record.

Sprout result: the job ran 22 min, 07:13–07:35 UTC, every task succeeding first time; the 32-CPU quota ran 7 machines at once. 648 records. Block time 7,962 s in all (877 s of seed fetches), the longest blocks 70 s (`40N_000E` and `40N_010W`), peak 5.0 GB.

| | `dams` | `water-works` |
| --- | --- | --- |
| Blocks with a COG | 287 | 278 |
| Features burned | 1,425,880 | 1,233,356 |
| Marked cells | 1,041,026,286 (1,037,842,486 reservoir, 3,183,800 dam) | 58,248,581 (53,320,748 canal, 3,300,999 pipeline, 1,203,675 wastewater, 423,159 weir) |
| Bytes | 569,012,249 (largest block `30N_090W`, 3,617,550) | 558,871,598 (largest `30N_110E`, 4,554,213) |
| Burn and write | 3,568 s | 3,504 s |

`python water/batch.py collect` wrote `dams-2026-10.vrt` and `water-works-2026-10.vrt`, with no nodata, and the STAC files `collection.json` and `<sprout id>.json` beside them. The dams STAC names both sources, licence `CC-BY-4.0 AND ODbL-1.0`. The pilot's scratch objects are deleted.

**Check against task 01.** Cut from the two VRTs:

| | Orange | Laos |
| --- | --- | --- |
| Seed rows (Overture ids) | 809, the same as task 01 | 1,799, the same as task 01 |
| `dams` cells | equal in every cell | 261 reservoir cells differ, the pilot's edge ties |
| `water-works` cells | equal in every cell | 2 canal cells differ, the same ties |

The Laos differences are the cell centres on a reservoir or canal edge explained under the sprout pilot. They are not on the window edge.

**Run record and cost.**

| Step | Task-hours (running, plus about 1.5 minutes of start-up a task) | Compute | Stored | Storage a month |
| --- | --- | --- | --- | --- |
| Global Dam Watch seed | laptop | none | 78,461,185 bytes | under $0.01 |
| Water seed and pilot | 0.86 + 0.5 on spot `e2-standard-4` | about $0.10 | 1,079,138,531 bytes | about $0.02 |
| Sprouts and pilot | 2.28 + 0.5 on spot `e2-highmem-2`, 100 GB `pd-standard` | about $0.13, plus under $0.01 of disk | 1,128,657,134 bytes | about $0.03 |

About $0.23 of compute in all, against $0.36–0.65 in the revised estimate and $0.35–0.70 in task 01's: the seed kept 3% of `base/water`, not 10–34%. Storage about $0.05 a month.

## Task 03 runs (3 December 2026)

`water/batch.py submit tiles` builds `water.pmtiles` in one task on the places Tippecanoe image, as energy's power-sites. Each block writes the features stored in it: an OpenStreetMap row from its own seed block, a Global Dam Watch row from the block holding its bbox centre (`water/tiles.py block_sources`). The neighbours' OpenStreetMap dams near the block, and the Global Dam Watch dams and reservoirs that the block's rows reach, are read too, so a dam keeps the OpenStreetMap name of the dam across a block edge.

```
python water/batch.py submit tiles --pilot 10N_100E,30S_030E [--approved]   # to scratch
python water/batch.py submit tiles --approved                                # gs://nature-watch-tiles/water/2026-10/v1/water.pmtiles
MAPBOX_ACCESS_TOKEN=pk... python water/preview.py [--remote]                 # http://localhost:5173/preview.html, the port the token allows
```

`water/preview.py` serves every archive in `data/water/tiles/` (or, with `--remote`, the published one) on a Mapbox map in placeholder blues, with buttons for Orange, Laos and Kruger and the card on click.

**Pilot, `10N_100E` and `30S_030E`.** The second block holds Kruger National Park, which the user asked to see. Submitted at 08:21 UTC as `water-2026-10-tiles-pilot-10n-100e-30s-030e-202612030821`: one spot `e2-standard-8`, 100 GB `pd-standard`. It wrote `gs://nature-watch-bucket/scratch/water/tiles/pilot/water-10N_100E-30S_030E.pmtiles` and its record.

```bash
gcloud batch jobs describe water-2026-10-tiles-pilot-10n-100e-30s-030e-202612030821 --location=europe-west1 --project=nature-watch-387210
```

Pilot result: 40 s of job, 13.6 s writing features, 10.9 s of Tippecanoe, peak 1.4 GB. 23,488 dams and reservoirs and 34,424 works, 115,152 features written, 15,964,637 bytes, zooms 2–13. The largest tile is 62,337 bytes at zoom 6, under Tippecanoe's 500 KB limit.

| Zoom | 2 | 4 | 6 | 8 | 10 | 12 | 13 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Tiles | 2 | 3 | 13 | 82 | 859 | 6,562 | 14,806 |
| Bytes | 11,116 | 27,162 | 268,947 | 593,616 | 1,858,710 | 3,674,544 | 5,567,324 |

**Check against task 01.** Inside the Laos window (0.05° in from its edge), the distinct feature properties at zooms 13, 10 and 8 equal the task 01 window archive's in every layer: 243 dams, 1,421 reservoirs and 101 works at zoom 13. Renders over imagery at zoom 8 and 13 of Laos and Kruger are in `data/water/renders/pilot-*.png` (not committed): the Phalaborwa Barrage reservoir follows the Olifants, and Nam Theun 2 sits on its lake.

**Revised cost, from the pilot.** For approval before the full job. Spot `e2-standard-8` about $0.14 an hour. 342 blocks store a feature. Every block fetches its own Energy seed block and its neighbours' when they hold dams: about 11.6 GB of Energy seed, read two to three times as the cache moves, at about 35 MB/s inside the region.

| Step | Work | Machine and time | Compute | Stored | Storage a month |
| --- | --- | --- | --- | --- | --- |
| `water.pmtiles` | 342 blocks, about 2.7 million dams, reservoirs and works (the sprouts' counts), about 5.3 million features written, then one Tippecanoe run | one spot `e2-standard-8`, 100 GB `pd-standard`, 45–90 minutes | about $0.10–0.21, plus about $0.01 of disk | 0.5–1.2 GB (the pilot: 275 bytes a row) | about $0.01–0.03 |

Against $0.10–0.30 and 1.5–4 GB in the task 01 estimate. The pilot used under 1 machine-minute, under $0.01.

**Full run.** Approved by the user on 3 December 2026 with the revised cost above. Submitted at 08:59 UTC as `water-2026-10-tiles-202612030859`: one task, 342 blocks, spot `e2-standard-8`, 100 GB `pd-standard`, one retry. It writes `gs://nature-watch-tiles/water/2026-10/v1/water.pmtiles` and its record `gs://nature-watch-bucket/scratch/water/tiles/water-all.json`.

```bash
gcloud batch jobs describe water-2026-10-tiles-202612030859 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete water-2026-10-tiles-202612030859 --location=europe-west1 --project=nature-watch-387210   # cancel
```

**Run record.** The job succeeded in 24 minutes, 09:02–09:26 UTC: 917 s fetching seeds and writing features for 342 blocks, 488 s of Tippecanoe, peak 2.0 GB. 1,425,138 dams and reservoirs and 1,231,529 works, 5,288,195 features written. It published `water.pmtiles`, 706,501,497 bytes, zooms 2–13, with `Cache-Control: public, max-age=31536000, immutable`.

| Zoom | Tiles | Bytes | Largest tile |
| --- | --- | --- | --- |
| 2 | 11 | 500,247 | 124,720 |
| 4 | 91 | 1,204,505 | 117,645 |
| 6 | 879 | 9,082,265 | 159,513 |
| 8 | 7,895 | 24,097,917 | 94,114 |
| 9 | 22,973 | 35,766,224 | 142,423 |
| 10 | 64,475 | 81,938,672 | 265,919 |
| 11 | 167,955 | 114,506,683 | 198,868 |
| 12 | 394,041 | 166,756,505 | 93,158 |
| 13 | 837,350 | 255,774,662 | 36,851 |

Every tile is under Tippecanoe's 500 KB limit, the largest 266 KB at zoom 10, and the archive did not extend past zoom 13, so `--drop-densest-as-needed` dropped no feature.

**Checks on the published archive.** A Range request with `Origin: http://localhost:5173` answers 206 with `Access-Control-Allow-Origin: http://localhost:5173` and the cache header. The metadata names the archive `water`, both recipe ids, and the attribution "Global Dam Watch v1.0, Lehner et al. 2024 (doi:10.1038/s41597-024-03752-9); © OpenStreetMap contributors, Overture Maps Foundation", with the layers `dams`, `reservoirs` and `works`. Inside the Orange window (0.05° in from its edge), which spans two blocks, the distinct feature properties at zoom 13 equal the task 01 window archive's: 230 dams, 307 reservoirs and 534 works. `python water/preview.py --remote` shows the published archive.

| Step | Machine and time | Compute | Stored | Storage a month |
| --- | --- | --- | --- | --- |
| Pilot | spot `e2-standard-8`, 40 s | under $0.01 | deleted | |
| `water.pmtiles` | spot `e2-standard-8`, 100 GB `pd-standard`, 24 minutes and start-up | about $0.06, plus under $0.01 of disk | 706,501,497 bytes | about $0.02 |

About $0.07 in all, against $0.10–0.21 in the revised estimate and $0.10–0.30 in task 01's. The scratch under `gs://nature-watch-bucket/scratch/water/` (the pilot archive, the job record and the job code, 40.7 MB) is deleted. No Batch job is left running.
