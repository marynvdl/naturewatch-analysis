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

## Task 03b runs (3 December 2026): reservoirs behind dams, version 2

The user saw dam walls in Kruger with no water behind them: OpenStreetMap tags much of that water only `natural=water`, which Overture files as `water/water`. The user chose that a water polygon, pond or lake an OpenStreetMap dam touches (within 0.0001°, about 10 m) is a reservoir too; rivers stay out. The user also chose to draw each Global Dam Watch card once: on its reservoir; otherwise on the nearest OpenStreetMap wall matched to it; otherwise on its point. The rules are in `cookbook/recipes/dams-2026-10-v2.yaml`. Version 1 (seed, `dams` sprout and archive) is kept as published, and `water-works` v1 is not rewritten.

- **Seed v2** (`gs://nature-watch-bucket/seeds/water/overture/2026-10-21.0/v2/`): the v1 rows, plus the touched water polygons, ponds and lakes. Each block reads the OpenStreetMap dams of itself and its eight neighbours from the Energy seed, so a dam stored across the block edge still counts. Each record counts the new rows as `touched_rows`.
- **`dams` sprout v2**: `submit sprout --layers dams`. The seed holds only touched polygons, so the sprout does not test the touch again. A touched polygon follows the v1 rule and is dropped where it meets a Global Dam Watch reservoir.
- **Cards in the archive.** A Global Dam Watch reservoir carries its dam's whole card, named as the dam (the OpenStreetMap name first). A dam with a Global Dam Watch reservoir is a dot with only `source` to zoom 9, and nothing after. A dam without one puts its card on the nearest matched OpenStreetMap wall (the wall keeps its `osm_id`), or else on its point. The tiles job reads neighbour dams within twice the match distance, so every block chooses the same wall.

**Window check (laptop).** The window reads already held every `base/water` row, so no new Overture read was needed. With the v2 rules, Orange gains 62 OpenStreetMap reservoirs (316 to 378) and Laos 45 (1,690 to 1,735). Against the v1 window sprouts, the only cell changes are none to reservoir: 6,665 cells in Orange and 6,795 in Laos. No dam cell changes. In Laos, 6 matched walls now carry a Global Dam Watch card.

**Pilots, `30S_030E` (Kruger).**

| Job | Result |
| --- | --- |
| `water-2026-10-seed-pilot-30s-030e-202612031139`, spot `e2-standard-4`, 22 s | 5,900 rows, 3,342,238 bytes: v1's 4,793 rows, plus 1,107 touched polygons (645 `water/water`, 440 `pond`, 22 `lake`). 9.9 s of query against v1's 4.4 s. Dams read from all 9 blocks. Written to the v2 seed path, as the full run would. |
| `water-2026-10-sprout-pilot-30s-030e-202612031142`, spot `e2-highmem-2`, 38 s | `dams` only: 5,971 features (v1 4,933), 1,742,603 reservoir cells (v1 1,682,333, +60,270, about 37 km²), 21,603 dam cells (unchanged). The neighbours' v2 seed did not exist yet, so the edges gain a little less than the full run will. Written to scratch. |
| `water-2026-10-tiles-pilot-30s-030e-202612031144`, spot `e2-standard-8`, 21 s | 5,969 dams and reservoirs and 3,080 works, 17,596 features, 2,458,111 bytes, zooms 2–13; the largest tile is 17,206 bytes. Written to scratch. |

At zoom 13, Jones-se-Dam (`w187708468`, 0.024 km²) and Mlondozi Dam (`w518082918`, 0.088 km²) each have a reservoir polygon with its name and card, behind their walls. All 279 Global Dam Watch cards in the block are drawn once: 270 on their reservoir, 4 on an OpenStreetMap wall (Engelhard Dam among them) and 5 on their point. At zoom 9, 277 Global Dam Watch dots carry only `source`.

**Revised cost, from the pilots.** For approval before the full jobs. Spot prices about $0.07 an hour for `e2-standard-4`, $0.045 for `e2-highmem-2` and $0.14 for `e2-standard-8`. The v1 runs cost $0.10 (seed), $0.13 (both sprouts) and $0.07 (archive).

| Step | Work | Machine and time | Compute | Stored |
| --- | --- | --- | --- | --- |
| Water seed v2 | 648 blocks in 20 tasks, reading `base/water` again with the Energy dams of each block and its neighbours. The pilot took 2.3 times v1's query time; the lake-dense blocks of Canada, Scandinavia and Siberia test the most polygons. | spot `e2-standard-4`, 1.5–4 task-hours, 15–40 minutes | about $0.15–0.35 | 1.2–2 GB |
| `dams` sprout v2 | 648 blocks, `dams` only | spot `e2-highmem-2`, 1.5–3 task-hours | about $0.08–0.15 | about 0.6 GB |
| `water.pmtiles` v2 | 342 blocks or a few more, one Tippecanoe run | one spot `e2-standard-8`, 25–45 minutes | about $0.07–0.12 | about 0.75 GB |

About $0.30–0.60 of compute in all, against $0.25–0.45 in the task file. The three pilots used about 1.5 machine-minutes, under $0.01. Keeping v1 and v2 side by side adds about $0.06 a month of storage.

**Seed, all blocks.** Approved by the user on 3 December 2026 with the revised cost above. Submitted at 12:04 UTC as `water-2026-10-seed-202612031202`: 20 tasks, 648 blocks (1–172 a task), spot `e2-standard-4`, 50 GB disk, up to 3 retries a task. It writes `gs://nature-watch-bucket/seeds/water/overture/2026-10-21.0/v2/`. `30S_030E` is skipped, done by the pilot.

```bash
gcloud batch jobs describe water-2026-10-seed-202612031202 --location=europe-west1 --project=nature-watch-387210
gcloud batch tasks list --job=water-2026-10-seed-202612031202 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete water-2026-10-seed-202612031202 --location=europe-west1 --project=nature-watch-387210   # cancel
```

The seed job SUCCEEDED, with all 20 tasks finishing in 14 minutes of wall time. All 648 blocks have a record, and 302 of them hold data. The v2 seed has 2,185,222 rows and 1,300,661,484 bytes. That is v1's 2,102,557 rows plus 82,665 touched polygons: 51,390 `water/water`, 23,227 `pond` and 8,048 `lake`. The blocks took 3,087 task-seconds in all, and the largest peak memory was 4.9 GB.

**Dams sprout, all blocks.** Submitted at 13:37 UTC as `water-2026-10-sprout-202612031335`: `--layers dams`, 20 tasks, 648 blocks (26–76 a task), spot `e2-highmem-2`. It writes `gs://nature-watch-bucket/sprouts/dams/2026-10/v2/blocks/`.

```bash
gcloud batch jobs describe water-2026-10-sprout-202612031335 --location=europe-west1 --project=nature-watch-387210
gcloud batch tasks list --job=water-2026-10-sprout-202612031335 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete water-2026-10-sprout-202612031335 --location=europe-west1 --project=nature-watch-387210   # cancel
```

That first sprout SUCCEEDED in 21 minutes. It had 1,504,153 features and 3,183,800 dam cells, the same as v1, but 1,971,660,586 reservoir cells against v1's 1,037,842,486. The touch rule had made great natural lakes reservoirs, because each has a dam on its shore or at its outlet. In the 12 blocks that grew most, these lakes made up 519,000 of the 530,000 km² added: the Caspian Sea (371,800 km²), Lake Huron, Lake Tanganyika, Lake Ontario and Ladoga. Tanganyika was touched only by a sand spit, `n3599761319`, tagged as a dam. Across the whole seed, 78,141 touched polygons do not meet a Global Dam Watch reservoir:

| Area | Polygons | Named as a reservoir |
| --- | --- | --- |
| over 100 km² | 55 | 0 |
| 10–100 km² | 356 | 18 |
| 1–10 km² | 2,123 | 220 |
| under 1 km² | 75,607 | 2,264 |

The user chose a cap. A touched polygon is a reservoir if it is at most 10 km², or at any size if its name matches the recipe's `reservoir_names`. The cap removes 822 of the 82,665 touched seed rows. Their dams are still drawn, and natural lakes left below the cap are for the correction mask. The cap applies when the seed is read, so the v2 seed stays as written. Its first sprout outputs were deleted.

**Dams sprout, second run.** Submitted at 17:22 UTC as `water-2026-10-sprout-202612031722`, with the same plan.

```bash
gcloud batch jobs describe water-2026-10-sprout-202612031722 --location=europe-west1 --project=nature-watch-387210
gcloud batch tasks list --job=water-2026-10-sprout-202612031722 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete water-2026-10-sprout-202612031722 --location=europe-west1 --project=nature-watch-387210   # cancel
```

The second sprout SUCCEEDED in 20 minutes. It has 1,503,737 features and 1,060,664,330 marked cells: 1,057,480,530 reservoir cells (v1 1,037,842,486, +19,638,044 or 1.9%) and 3,183,800 dam cells, the same as v1. No block lost reservoir cells. The largest gains are 2.5 million cells in `40N_080W` and 2.2 million in `60N_010E`. `python water/batch.py collect --layers dams` wrote `dams-2026-10.vrt`, `collection.json` and `dams-2026-10-v2.json` beside the blocks.

**Tiles.** Submitted at 18:00 UTC as `water-2026-10-tiles-202612031759`: 1 task, 342 blocks, spot `e2-standard-8`. It writes `gs://nature-watch-tiles/water/2026-10/v2/water.pmtiles`.

```bash
gcloud batch jobs describe water-2026-10-tiles-202612031759 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete water-2026-10-tiles-202612031759 --location=europe-west1 --project=nature-watch-387210   # cancel
```

**Tiles run record.** The job SUCCEEDED in 36 minutes, 18:03–18:39 UTC: 1,545 s fetching seeds and writing features for 342 blocks, 565 s of Tippecanoe, peak 2.9 GB. 1,502,886 dams and reservoirs and 1,231,529 works, 5,406,330 features written. It published `water.pmtiles`, 739,823,479 bytes (v1 706,501,497), zooms 2–13, with `Cache-Control: public, max-age=31536000, immutable`. Its description names `dams-2026-10-v2` and `water-works-2026-10-v1`, and its attribution names Global Dam Watch v1.0, OpenStreetMap and Overture.

| Zoom | Tiles | Bytes | Largest tile |
| --- | --- | --- | --- |
| 2 | 12 | 373,047 | 96,361 |
| 3 | 31 | 621,839 | 86,181 |
| 4 | 95 | 1,135,237 | 104,398 |
| 5 | 275 | 2,207,857 | 80,262 |
| 6 | 888 | 9,318,168 | 162,318 |
| 7 | 2,695 | 16,725,094 | 112,582 |
| 8 | 7,898 | 25,148,806 | 105,569 |
| 9 | 22,983 | 37,490,180 | 142,505 |
| 10 | 64,565 | 85,005,376 | 265,919 |
| 11 | 168,559 | 119,424,603 | 198,868 |
| 12 | 396,709 | 175,021,885 | 93,158 |
| 13 | 846,564 | 269,917,060 | 36,851 |

Every tile is under Tippecanoe's 500 KB limit.

**Checks (4 December 2026).**

- Cut from the v1 and v2 `dams` VRTs, the only cell changes are none to reservoir: 6,665 cells in Orange, as on the laptop, and 6,823 in Laos. Laos is 28 more than on the laptop, because the full run also reads dams beyond the window. No dam cell changes.
- A range request for the archive answers 206, with `Access-Control-Allow-Origin` for `http://localhost:5173` and the immutable cache header.
- Orange at zoom 13: v1 has 613 cards and v2 636. Every v1 card is still there, except 39 Global Dam Watch point cards. Each of those 39 is now on its Global Dam Watch reservoir, for example Vanderkloof Dam, with the alternative name P.K. le Roux, a height of 107 m and the year 1978. The 62 new cards are the new OpenStreetMap reservoirs (316 to 378). Two Global Dam Watch dams with neither a reservoir nor a wall keep their card on the point.

**Cost of the v2 runs.** Running hours come from the task events, plus about 3 minutes of start-up for each machine:

| Job | Running hours | Cost |
| --- | --- | --- |
| Three `30S_030E` pilots | under 0.1 | under $0.01 |
| Seed `water-2026-10-seed-202612031202`, spot `e2-standard-4` | 1.14 | about $0.15 |
| First dams sprout `water-2026-10-sprout-202612031335`, spot `e2-highmem-2`, outputs deleted | 2.17 | about $0.14 |
| Second dams sprout `water-2026-10-sprout-202612031722` | 2.16 | about $0.14 |
| Tiles `water-2026-10-tiles-202612031759`, spot `e2-standard-8` | 0.60 | about $0.09, plus about $0.01 of disk |

The total is about $0.55. The scratch under `gs://nature-watch-bucket/scratch/water/` (the job code, the pilot sprout and archive, and the tiles record) is deleted, and no job or machine is left running. The estimate was $0.30–0.60, and the first sprout was the only extra run. The new objects hold about 2.6 GB: the seed 1.30 GB, the sprout 0.58 GB and the archive 0.74 GB. That costs about $0.05 a month.


## Task 03c runs (4 December 2026)

Task 03c adds water named as a dam or reservoir, natural lakes drawn as lakes, and borrowed names. Its rules are in `cookbook/recipes/dams-2026-10-v3.yaml`.

**Word count (laptop).** `python water/words.py read` read only the id, subtype, class, primary name and bbox columns of Overture `base/water` `2026-10-21.0` from its public bucket. It found 693,222 named `water/water`, `pond` and `lake` rows in 506 s and wrote a 26.8 MB file, at no charge. `python water/words.py count` matched each word on its own. Rows a dam already touches are those the v2 seed holds. The area is the bbox area, an upper bound. Pond words are counted up to 10 km².

| Word | List | Rows | Not touched by a dam | Their bbox km² | Examples |
| --- | --- | --- | --- | --- | --- |
| étang* | pond words | 12,928 | 12,525 | 1,555 | Étang de Bellanoiset, Étangs des Baraques, Étang Minet |
| *teich* | pond words | 11,278 | 11,098 | 415 | Schwanenteich, Oberer Teich, Schafteich |
| tank | reservoir words | 9,752 | 9,558 | 382 | Karadiyankulam Tank, Mays Tank, Hanging Tank |
| rybník* | pond words | 5,071 | 4,987 | 470 | Nový rybník, Horní rybářský rybník, Horní rybník |
| reservoir* | reservoir words | 4,283 | 3,243 | 4,017 | Rough Creek Reservoir, Oknoname 107010 Reservoir, Wild Bill Number Ten Reservoir |
| пруд* | pond words | 3,260 | 3,008 | 862 | Григоровский пруд, Пруд, Бибиковский пруд |
| dam | reservoir words | 2,558 | 2,112 | 620 | Black Flats Dam, Maroela Dam, Keiser Dam |
| 水库 | reservoir parts | 2,645 | 983 | 4,552 | 枣儿湾水库, 夏家水库, 潼溪水库 |
| açude* | reservoir words | 1,001 | 912 | 386 | Açude Maria Leite, Açude, Açude para gado |
| wewa | reservoir words | 715 | 685 | 205 | Lewgolla Wewa, Sirisarawaththa Wewa, Wewa |
| ставок | pond words | 694 | 617 | 144 | Дідорівка ставок, Пуківський ставок, Середній ставок |
| mill pond* | reservoir words | 525 | 432 | 54 | Mill pond, Delano Mill Pond, Mill Pond |
| 저수지 | reservoir parts | 437 | 426 | 108 | 용두암저수지, 호국저수지, 시곡저수지 |
| став | pond words | 357 | 295 | 105 | Кам'янецький став, Майорський став, Холодецький став |
| gölet* | reservoir words | 550 | 289 | 30 | Karaağaçlar Göleti, Taşlı Göleti, Yukarı Çavundur Göleti |
| tanks | reservoir words | 268 | 256 | 1 | Twin Tanks, Carr Tanks, Windy Tanks |
| represa* | reservoir words | 303 | 190 | 4,293 | Represa do Couto, Represa de Oxidación, represa local |
| zbiornik* | reservoir words | 189 | 181 | 18 | zbiornik p.poż., Zbiornik, Zbiornik przeciwpożarowy OSP Uwieliny |
| presa* | reservoir words | 288 | 180 | 428 | Presa Cuauhtemoc, La Presa del Pozo, Presa los carros |
| nádrž* | reservoir words | 208 | 172 | 6 | Požiarna nádrž Kamenný potok, vodná nádrž Levkuška, Požiarná vodná nádrž Dolina |
| embalse* | reservoir words | 395 | 162 | 1,109 | Embalse Mamito, Embalse Cono das Trompas, Embalse La Joya |
| embung | reservoir words | 140 | 130 | 2 | Embung A ITERA, Embung Pulu Warung, Embung |
| водохранилищ* | reservoir words | 149 | 114 | 1,124 | Нижне-Тагильское водохранилище, Рузинское водохранилище, Сысойское водохранилище №9 |
| barrage* | reservoir words | 213 | 113 | 1,649 | Barragem Tocão, Barragem Cana Brava, Barragem de Cima |
| millpond* | reservoir words | 158 | 102 | 26 | Premium Millpond, Abells Millpond, Wrights Millpond |
| réservoir* | reservoir words | 96 | 88 | 24 | Réservoir Gouin, Réservoir Gouin, Réservoir Baskatong |
| speicher* | reservoir words | 92 | 82 | 22 | Speicher Fischkalter, Speicher Rottenbach (verlandet), Speicher |
| яз | reservoir words | 109 | 78 | 63 | яз. Ошане, яз. Света, яз. Тотлебенов вал |
| سد | reservoir words | 155 | 69 | 147 | سد النبك, سد قره‌قشون, سد قجور |
| barragem | reservoir words | 119 | 68 | 1,519 | Barragem Tocão, Barragem Cana Brava, Barragem de Cima |
| stausee* | reservoir words | 91 | 54 | 19 | Stausee Rehnenmühle, Stausee Oberwald, Stausee Döllstedt |
| อ่างเก็บน้ำ | reservoir parts | 61 | 50 | 83 | อ่างเก็บน้ำห้วยวังนอง, อ่างเก็บน้ำคลองมดแดง, อ่างเก็บน้ำห้วยขี้หนู |
| ダム | reservoir parts | 73 | 47 | 7 | 鉱滓ダム, 城端ダム湖, 鉱滓ダム」 |
| retenue* | reservoir words | 58 | 44 | 7 | Bassin de Retenue du Parc, Retenue de Pincemaille, Retenue de Baussaine |
| водосховищ* | reservoir words | 59 | 43 | 187 | Водосховище, Карлівське водосховище, Макіївське резервне водосховище (Ясиновське) |
| waduk | reservoir words | 52 | 41 | 24 | Waduk, Waduk Grogol, Waduk Ngradin |

Fewer than 40 each: 貯水池 (29), язовир* (22), jagüey* (19), serbatoio (17), talsperre* (15), přehrad* (14), tározó* (11), tranque (11), tekojärvi (10), bwawa (9), bendungan (8), baraj (7), staubecken (6), đập (6), barajı (5), 水庫 (5), invaso (4), barajul (3), diga (3), akumulacij* (1), 댐 (1). None: hồ chứa, stuwmeer*, empangan, tranques, जलाशय, बांध, ອ່າງເກັບນ້ຳ.

All lists together match 59,355 rows. 53,498 of them no dam touches, with at most 23,251 km² of bbox, before those meeting a Global Dam Watch reservoir are dropped. Of the 57 untouched matches over 40 km², 55 are reservoirs, such as Srisailam, Água Vermelha, Curuá-Una and 江垭水库. The other two are natural lakes: Muskrat Dam Lake, named after a place in Ontario, and Beaver Dam Lake. Three changes followed from this:
- `not_words` (beaver dam, beaverdam, muskrat dam, 66 names) are cut out of a name before it is matched, so "Beaver Dam Reservoir" still matches.
- `baraj*` became baraj, barajı and barajul, since it matched "Laguna Barajas".
- `tranque*` became tranque and tranques, since it matched "Laguna Tranqueral".

No word was dropped. Fire ponds (zbiornik p.poż., požární nádrž) and water tanks (serbatoio) are artificial storage too, as OpenStreetMap tags them, and together they hold under 20 km². Oxidation ponds named "represa" are artificial, and there are few of them.

`spaarbekken*` was added after the count on the user's request (4 December 2026). "lake" and "meer" were left out. A dam touches 4.8% of the 108,992 names with "lake" and 1.3% of the 316 with "meer", against 17.4% for "dam" and 2.8% for all named water. "lake" would bring back Lake Superior and Lake Victoria, and "meer" adds mostly natural peat lakes and sand pits.

**Natural lakes (laptop).** `python water/batch.py lakes` reads the Global Dam Watch seed and the local water seed (`data/water/seed-v2`, whose tagged reservoirs equal v3's). It writes `data/water/natural-lakes.parquet`: 148 of the 171 `LAKE_CTRL = Yes` reservoirs, 208,190 km², among them Lake Victoria, Baikal, Lake Winnipeg, Ontario, Onega, Vänern, Saimaa and the IJsselmeer. The other 23 stay reservoirs:
- because OpenStreetMap tags at least half their area as a reservoir, for example Manicouagan, Tharthar, Kovdozero, Lake Pedder, Blåsjø, Satpara and a dozen Norwegian and Chinese lakes;
- or because their reservoir name says so: Notigi Reservoir and Garden Lake Reservoir.

The first version also tested the dam names. It kept 18 lakes, among them Onega ("Upper Svir Dam") and Lac Saint-Jean, because nearly every dam name says dam. Only `RES_NAME` is tested now.

**Laptop check (4 December 2026).** A Kruger window (30.85–32.05°E, 25.55–22.3°S) was added to `boxes.yaml` and read with `python water/seed.py infra`, `gdw` and `basewater` (Overture's public bucket, 7,657 base/water rows, no charge). The v2 baseline was built with the code on `main` in a separate worktree. Both ran `python water/sprout.py features` and `window` on the same window reads.

| Window | Reservoir cells v2 → v3 | Cell changes | New OpenStreetMap reservoirs | Names gained (OSM walls, GDW dams, GDW reservoirs, OSM reservoirs) |
| --- | --- | --- | --- | --- |
| Orange | 642,795 → 642,796 | none to reservoir: 1 | 7 "Cement Dam" or "Old Cement Dam", each under 0.001 km² | 0, 0, 0, 0 |
| Kruger | 154,645 → 155,834 | none to reservoir: 1,189 | 47, such as Lugmag, Silolweni, Big, Marheya, Mantimahle, Makhohlola and Berg-en-Dal Dam | 49, 19, 18, 0 |
| Laos | 949,651 → 949,752 | none to reservoir: 101 | 3: Đập Hao Hao, Đập Trang Lầy, Nong Dam | 6, 3, 3, 2 |

No cell changed otherwise, no OpenStreetMap reservoir was lost and no dam cell changed. None of the 148 natural lakes is in these windows.

In Kruger:
- Makhohlola Dam, Silolweni Dam and Nshawu Dam are reservoirs. Zambhala Waterhole is not.
- Global Dam Watch reservoir 24252, which had no name in v2, is now Mtshawu Dam on both its reservoir and its dot.

Names are still missing on many features. In Kruger, 205 of 237 OpenStreetMap walls and 297 of 383 OpenStreetMap reservoirs have no name, because neither the wall nor its water is named. Orange's farm dams and reservoirs are almost all unnamed.

**Natural lakes list.** `python water/batch.py lakes --upload` wrote `gs://nature-watch-bucket/seeds/water/overture/2026-10-21.0/v3/natural-lakes.parquet` (148 rows, GDW_ID and share). The sprout and tiles jobs fetch it with the Global Dam Watch seed.

**Pilots.** Approved with the task file on 4 December 2026. The seed pilot was submitted at 07:25 UTC as `water-2026-10-seed-pilot-30s-030e-202612040724`: one task, block `30S_030E`, spot `e2-standard-4`. It writes `gs://nature-watch-bucket/seeds/water/overture/2026-10-21.0/v3/30S_030E.parquet`. The sprout and tiles pilots follow once it has a record.

```bash
gcloud batch jobs describe water-2026-10-seed-pilot-30s-030e-202612040724 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete water-2026-10-seed-pilot-30s-030e-202612040724 --location=europe-west1 --project=nature-watch-387210   # cancel
```

The seed pilot SUCCEEDED in 22 s, with the block written in 10.7 s at a peak of 0.65 GB. It has 6,036 rows against v2's 5,900. The 136 new rows are water polygons (645 → 731), ponds (440 → 479) and lakes (22 → 33) named as a dam, reservoir or pond that no dam touches. The other classes are unchanged. Of the polygon, pond and lake rows, 221 have a listed name.

The sprout pilot (`--layers dams`) was submitted at 08:20 UTC as `water-2026-10-sprout-pilot-30s-030e-202612040817`, writing to `gs://nature-watch-bucket/scratch/water/pilot/`. The tiles pilot was submitted at 08:21 UTC as `water-2026-10-tiles-pilot-30s-030e-202612040818`, writing to `gs://nature-watch-bucket/scratch/water/tiles/pilot/water-30S_030E.pmtiles`.

```bash
gcloud batch jobs describe water-2026-10-sprout-pilot-30s-030e-202612040817 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete water-2026-10-sprout-pilot-30s-030e-202612040817 --location=europe-west1 --project=nature-watch-387210   # cancel
gcloud batch jobs describe water-2026-10-tiles-pilot-30s-030e-202612040818 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete water-2026-10-tiles-pilot-30s-030e-202612040818 --location=europe-west1 --project=nature-watch-387210   # cancel
```

The sprout pilot SUCCEEDED in 41 s: 6,098 features and 1,730,092 reservoir cells, against 1,726,135 in the published v2 block. That is 3,965 cells gained and 8 lost. The 8 are on the west edge at 30.0°E, where the neighbour's v3 seed did not exist yet, as in the v2 pilot. Dam cells are unchanged at 21,603. Peak memory was 4.9 GB.

The tiles pilot SUCCEEDED in 23 s: 17,850 features written, 2,510,941 bytes, largest tile 17,429 bytes.

At zoom 13 over Kruger, against the published v2 archive:
- There are 707 cards against 660. None is lost, and the 47 new ones are the named reservoirs.
- 149 cards are named, against 54.
- Each Global Dam Watch id carries one card.
- Makhohlola Dam (`w187428021`), Silolweni Dam (`w183415130`) and Nshawu Dam (`w118115639`) are reservoirs with their names. Global Dam Watch reservoir 24252 is named Mtshawu Dam. Zambhala Waterhole is not drawn.

**Revised cost, from the pilots.** For approval before the full jobs. Spot prices are those of task 03b. The pilot blocks took about as long as v2's (seed 10.7 s against 9.9 s, sprout 23.9 s against 23.7 s), so the v3 runs should cost what the v2 runs did:

| Job | Machine | Expected | Cost |
| --- | --- | --- | --- |
| Seed, 647 blocks | 20 spot `e2-standard-4` | about 1.2 task-hours, 15–20 minutes | about $0.15 |
| Dams sprout, 648 blocks | 20 spot `e2-highmem-2` | about 2.2 task-hours, 20–25 minutes | about $0.14 |
| Tiles | one spot `e2-standard-8` | about 35–40 minutes | about $0.10, with disk |

The total is about $0.40 ($0.35–0.50), and the pilots cost under $0.01. The new objects hold about 2.7 GB (seed 1.35, sprout 0.58, archive 0.76), about $0.05 a month.

**Seed, all blocks.** Approved by the user on 4 December 2026 with the revised cost above. Submitted at 09:06 UTC as `water-2026-10-seed-202612040905`: 20 tasks, 648 blocks (1–172 a task), spot `e2-standard-4`. It writes `gs://nature-watch-bucket/seeds/water/overture/2026-10-21.0/v3/`. `30S_030E` is skipped, since the pilot wrote it.

```bash
gcloud batch jobs describe water-2026-10-seed-202612040905 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete water-2026-10-seed-202612040905 --location=europe-west1 --project=nature-watch-387210   # cancel
```

The seed job succeeded in 863 s: 648 block records, 302 with data, 2,238,589 rows, 136,032 of them touched by a dam.

**Dams sprout, all blocks.** Submitted at 13:23 UTC as `water-2026-10-sprout-202612041321`: 20 tasks, 648 blocks (26–76 a task), spot `e2-highmem-2`. It writes `gs://nature-watch-bucket/sprouts/dams/2026-10/v3/blocks/`.

```bash
gcloud batch jobs describe water-2026-10-sprout-202612041321 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete water-2026-10-sprout-202612041321 --location=europe-west1 --project=nature-watch-387210   # cancel
```

The sprout succeeded in 1,290 s: 648 records, 289 blocks with data, 1,556,385 features (v2: 1,503,737). Dam cells are the same as v2 in every block (3,183,800). Reservoir cells fell from 1,057,480,530 to 666,573,973: 137 blocks gained and 53 lost. Every one of the 395,886,582 cells lost lies within 0.01° of a natural lake's GDW outline; none lie outside.

**Tiles.** Submitted at 14:40 UTC as `water-2026-10-tiles-202612041438`: 1 task, 342 blocks, spot `e2-standard-8` on the places Tippecanoe 2.79.0 image. It writes `gs://nature-watch-tiles/water/2026-10/v3/water.pmtiles`.

```bash
gcloud batch jobs describe water-2026-10-tiles-202612041438 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete water-2026-10-tiles-202612041438 --location=europe-west1 --project=nature-watch-387210   # cancel
```

**Tiles run record.** The job SUCCEEDED in 40 minutes, 14:41–15:21 UTC: 1,623 s fetching seeds and writing features for 342 blocks, 716 s of Tippecanoe, peak 2.1 GB. 1,555,504 dams and reservoirs (v2 1,502,886) and 1,231,529 works, 5,511,651 features written. It published `water.pmtiles`, 748,105,123 bytes (v2 739,823,479), zooms 2–13, with `Cache-Control: public, max-age=31536000, immutable`. Its description names `dams-2026-10-v3` and `water-works-2026-10-v1`, and its attribution names Global Dam Watch v1.0, OpenStreetMap and Overture.

| Zoom | Tiles | Bytes | Largest tile |
| --- | --- | --- | --- |
| 2 | 12 | 370,645 | 95,602 |
| 3 | 32 | 617,973 | 87,060 |
| 4 | 96 | 1,135,094 | 104,873 |
| 5 | 275 | 2,228,029 | 80,782 |
| 6 | 889 | 9,391,287 | 162,560 |
| 7 | 2,695 | 17,153,373 | 113,646 |
| 8 | 7,893 | 25,703,759 | 105,536 |
| 9 | 22,963 | 38,168,233 | 142,736 |
| 10 | 64,489 | 86,635,888 | 266,017 |
| 11 | 168,158 | 120,998,412 | 198,868 |
| 12 | 394,635 | 176,133,778 | 93,158 |
| 13 | 836,160 | 267,753,969 | 36,851 |

Every tile is under Tippecanoe's 500 KB limit.

**Checks (4 December 2026).**

- Cut from the v2 and v3 `dams` blocks, the only cell changes are none to reservoir: Orange 642,795 → 642,796, Kruger 154,645 → 155,834, Laos 949,724 → 949,825. No dam cell changes.
- Lake Victoria (32.5–33.5°E, 1–2°S) has 15 reservoir cells left, against 15,342,108 in v2. They are a strip on the Tanzanian shore at 33.49°E, a reservoir on land. Baikal (107.5–108°E, 53–53.5°N) has none, against 3,474,375. Lake Pedder (517,878) and Manicouagan (372,358) keep every cell.
- A range request for the archive answers 206, with `Access-Control-Allow-Origin` for `http://localhost:5173` and the immutable cache header.
- Orange at zoom 13: every v2 card is still there: 23 dams, 13 works, and 48 reservoirs, now 50.

**Cost of the v3 runs.** Running hours come from the task events, plus about 3 minutes of start-up for each machine:

| Job | Running hours | Cost |
| --- | --- | --- |
| Three `30S_030E` pilots | under 0.1 | under $0.01 |
| Seed `water-2026-10-seed-202612040905`, spot `e2-standard-4` | 1.19 | about $0.15 |
| Dams sprout `water-2026-10-sprout-202612041321`, spot `e2-highmem-2` | 2.20 | about $0.14 |
| Tiles `water-2026-10-tiles-202612041438`, spot `e2-standard-8` | 0.66 | about $0.10, plus about $0.01 of disk |

The total is about $0.40, within the estimate of $0.35–0.50. The scratch under `gs://nature-watch-bucket/scratch/water/` is deleted, and no job or machine is left running. The new objects hold about 2.7 GB: the seed with `natural-lakes.parquet` 1.33 GB, the sprout 0.57 GB and the archive 0.75 GB. That costs about $0.05 a month.
