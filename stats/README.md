# Stats

How the pipelines fit together is [`docs/pipelines.md`](../docs/pipelines.md). This page has two parts: the cropland v1 run of 22 October 2026 (`cropland.py`), and the [ledger sample](#ledger-sample-stats-ledger-task-03) (`ledger.py`) of the Stats Ledger parcel, which resumes the Stats Pipeline. The folder was `facts/` until Database Honing task 07. Do not submit a run until the parcel's tasks 04 and 05 are approved.

## Cropland v1 run (22 October 2026)

Counts the sprout raster inside the current boundary of each South Africa conservation area in the app's `listed_places`, and writes three `place_stats` rows per place in one `stat_runs` row. The recipe is the catalog. This script reads it and does not edit it. The published run is a Google Batch job in `europe-west1`, started by hand. There is no orchestrator in this release, and no GitHub workflow for this step. Batch deletes the virtual machine when the task ends.

The hosted run of 22 October 2026 is recorded below. It wrote 941 rows to `facts`, before `place_stats` existed. App task 07 copied them as 2,823 `place_stats` rows of one run on each place's version 1 boundary.

A run first refuses unless the sprout is in `sprouts` and the method is in `stat_methods` with this script's summary. The app's migrations register both. It then stores a `running` run with its selection, the Batch job id, and the commit, and commits it. Every value and the run's `succeeded` status are written in one transaction. If anything fails after the run is stored, the run becomes `failed`, and no values are kept. `submit` stops when `stats/` or `cookbook/` has uncommitted changes, so the stored commit is what ran.

### Overlap

Count each place on its own. Ground shared by two places stays in both rows. A total across places has to union the boundaries first. This step does not write a total.

### What is stored

The sprout is `gs://nature-watch-bucket/sprouts/cropland/2024/v1/cropland-2024-zaf.tif`. The job reads its `version` and `class_values` metadata and stops if they differ from the recipe.

Each place gets one row per stat, on its current boundary, for the sprout's period (2024), with sprout `cropland-2024-v1` and method `area-weighted-spheroid-v1`.

| `stat_id` | Value |
| --- | --- |
| `crops_area` | Cropland inside the boundary, in km² |
| `crops_percent` | `100 × crops_area / valid km²`, or `0` when the valid area is `0` |
| `valid_coverage` | `valid km² / place_boundaries.area_km2` |

Valid square kilometres are the same pixel sum for values `0` and `1`. Value `255` and pixels outside the raster are left out. They are not a stored stat. `valid_coverage × place_boundaries.area_km2` returns them.

A pixel contributes the fraction of its area inside the boundary, multiplied by the WGS84 spheroidal area of the whole pixel. That is the same spheroid as `place_boundaries.area_km2`. The raster is not resampled. The count uses the full-resolution pixels.

The three numbers are stored at full precision. Shown square kilometres use two decimal places, which is one hectare. Percent uses one decimal place. Valid coverage uses three decimal places.

`stat_methods.summary` carries this formula (`fact_methods` until app task 07). The app migration that added it is `supabase/migrations/20261022190000_fact_methods.sql` in `naturewatch-app`.

### Independent check

Before any row is written, the job checks three places and stops if a check fails.

- The two smallest pilot places between 10 and 50 km² are counted again by polygon intersection on the same grid. Cropland and valid area must agree within 0.01 km².
- The largest pilot place is counted again by pixel centre. Cropland and valid area must agree within 1 percent.

Run on 22 October 2026. The stored figure is the area-weighted count. The other figure is the check.

| Place | Check | Stored km² | Other km² |
| --- | --- | --- | --- |
| Sardaville Game and Holiday Farm | intersection, cropland | 0.648454 | 0.648454 |
| Sardaville Game and Holiday Farm | intersection, valid | 10.010497 | 10.010497 |
| Biddulphsberg Oord Private Nature Reserve | intersection, cropland | 1.793736 | 1.793736 |
| Biddulphsberg Oord Private Nature Reserve | intersection, valid | 10.045730 | 10.045730 |
| Kruger National Park | pixel centre, cropland | 11.455618 | 11.452442 |
| Kruger National Park | pixel centre, valid | 19162.348919 | 19162.401447 |

### Run

The laptop needs the GDAL Python bindings. From the repository root, with the virtualenv that already has them:

```bash
.venv/bin/pip install -r cookbook/requirements.txt -r stats/requirements.txt
.venv/bin/python -m pytest stats
```

`pytest` uses a few synthetic pixels. It does not read the South Africa raster and it does not write to the database.

The pilot run is the Batch job. Export `DATABASE_URL` for the command below, the same variable as the place import. Do not commit it. This creates secret `naturewatch-facts-database-url` in `europe-west1`, grants the Batch service account access, and submits one spot `e2-standard-4`. The database URL is not stored in the job spec.

```bash
python stats/cropland.py submit
```

### Cost for this step

Run on 22 October 2026 as Batch job `facts-cropland-2024-v1-20261022180517` in `europe-west1`. Spot `e2-standard-4`. The first attempt was preempted after a few minutes, before it wrote any rows. Batch retried once. That virtual machine was removed when the task ended. No virtual machine was left running.

941 places. The successful Python process took 432 seconds and peaked at 1,479,888,896 bytes. Counting the polygons took 168 seconds. The five largest places took 37.5 percent of that counting time, so they did not dominate it. Kruger National Park was the slowest of them, at 19 seconds. The Batch task, including the preempted attempt, the image start, and the package install, ran for 872 seconds.

Compute for both attempts is a few cents at the spot price. Reading the 39 MB raster in Europe and writing 941 rows is a fraction of a cent. The scratch copies were deleted. The database URL is in secret `naturewatch-facts-database-url`.

## Ledger sample (Stats Ledger task 03)

`ledger.py` builds the ledger on the laptop for three windows and the South Africa cropland, and checks it. Nothing is written to the bucket or the database. The design is in the [Stats Ledger parcel](https://github.com/marynvdl/naturewatch-app/blob/develop/docs/parcels/stats-ledger.md).

- **Tally.** For each sprout and year, every cell holds the sum of (pixel spheroid area × the pixel's value for the band), in km², summed in float64. The pixel area is `pixel_area_km2` of the 22 October run. The cells lie on the sprout grid.
- **Cover.** Each boundary is cut into 1° pieces. A cell the piece contains is interior. A cell whose inside the piece's edge crosses is rim. A cell the piece only touches is neither. Covers are Parquet, written through a file handle because GDAL's own Arrow has already registered the local file system.
- **Stat.** A stat is the sum of the interior cells' tallies, plus the rim cells counted at full resolution with `area-weighted-spheroid-v1`: one exactextract call for each 1° piece, with one feature for each rim cell's part.
- **Reverse index.** It maps each cell to the boundaries whose cover touches it.
- **Corrections.** Cropland is counted with the corrections snapshot that the `-v4` recipes name. A pixel whose centre is inside a `remove` correction is not cropland, as in the tiles.

The columns are 21 sprouts with 87 bands, read from the recipes:

| Column | Bands |
| --- | --- |
| `cropland-<year>-v2`, 2015–2024 | `valid`, `crops` |
| `buildings-2023-v2` | `valid`, `built` (Σ share × area) |
| roads, railways, power lines, power sites, water works, `dams-2026-10-v3`, oil and gas sites | one per kind of the first band |
| mines, pipelines | `any` |
| `hansen-gfc-2025-v1` | `loss_2001` … `loss_2025`, where `treecover2000` ≥ 10% |

The threat sprouts and Hansen have no nodata, so they have no `valid` band. GLAD cropland is 0 over water, not nodata, so the cropland `valid` area is not a land area.

### Run

```bash
.venv/bin/pip install -r cookbook/requirements.txt -r stats/requirements.txt
.venv/bin/python -m pytest stats/test_ledger.py
python stats/ledger.py places     # read-only selects through the Supabase CLI in ../naturewatch-app
python stats/ledger.py fetch      # needs gcloud; the token stays in the process
python stats/ledger.py cropland
python stats/ledger.py windows
```

Everything is kept in `data/ledger-sample/`, which git ignores. The results are in `data/ledger-sample/results/`.

### Windows

Chosen with the user on 19 December 2026. Each window counts the current eligible boundaries under the 100,000-vertex cap whose box meets it, each clipped to the window.

| Window | Bounds | Boundaries |
| --- | --- | --- |
| `kruger-south` | 31–32° E, 25–26° S | 17: Kruger, Barberton, Songimvelo and 11 smaller reserves, Lubombo biosphere reserve, Barberton Makhonjwa, the Limpopo lowveld and Maputaland ecoregions |
| `selous-nyerere` | 37.5–38.5° E, 7.5–10.5° S | 16: Selous G.R., Nyerere National Park, Mikumi, five WMAs and other areas, Selous World Heritage site, the Eastern Arc and Southern Swahili ecoregions. It crosses the 10° S block edge |
| `niger-delta` | 6–7° E, 4.5–5.5° N | 15: nine reserves and forests, Upper Orashi Ramsar site, five ecoregions |

The Western Polynesian ecoregion also matches the Tanzania window, because its box spans the antimeridian. Its clip is empty, so it drops out.

### Checks

**Windows.** Each column of every place at every cell size is compared with a direct count. The direct count is a full-resolution exactextract count of the same clipped shape, with no cells. There were 0 failures. The worst difference was 7.3e-10 km². The figures read back from float32 tallies also stay within the tolerance (0.01 km², or 0.001%).

**Cropland against the 22 October run.** All 941 places were counted with cropland 2024 v2, each on the boundary version its stored rows used. All 941 are still current.

- **856 places agree.** They match within the tolerance at every cell size.
- **85 places differ, in their valid area only.** The ledger is larger in every case, by 0.01–9.3 km². Three of them also differ in cropland: Natal Drakensberg Park by 0.111 km², Mzimkulwana by 0.027 km² and Addo by 0.021 km².
- **The cause is the v1 clip.** The places lie on the border or the coast. Sprout v1 was clipped to the South African mainland, and v2 has no clip. Counted only where v1 has data, v2 gives all 85 stored rows to within 3.5e-9 km², and no pixel differs between v1 and v2 there. The cell sizes do not change any of this.
- **Corrections change none of the 941 places.** No area of the 16 December snapshot (103 areas) touches the South Africa box.

### Cell size

These are the three windows together (59,880 km²) and the 941 South Africa places, measured on the laptop from local copies.

| | 0.01° | 0.02° | 0.05° |
| --- | ---: | ---: | ---: |
| Tally COGs, float32, windows | 3,314,666 B | 1,509,935 B | 627,879 B |
| Tally COGs, float64, windows | 6,817,148 B | 2,979,108 B | 1,192,953 B |
| Global tallies, float32, at 150 million km² of land | about 8.3 GB | about 3.8 GB | about 1.6 GB |
| Tally time, windows, all columns | 9.2 s | 8.4 s | 8.1 s |
| Rim cells per perimeter km, South Africa | 1.10 | 0.50 | 0.17 |
| Rim pixels per place, South Africa, median | 51,200 | 96,000 | 200,000 |
| Rim pixels per place, South Africa, maximum | 10,976,000 | 19,705,600 | 39,280,000 |
| Cover time, 941 places | 3.2 s | 1.7 s | 0.9 s |
| Count time, 941 places, one column | 10.7 s | 9.9 s | 9.7 s |
| Count time, windows, all columns | 17.3 s | 17.7 s | 25.8 s |

The global figures leave out ocean, which compresses to almost nothing. Counting every 10° block with data at most doubles them.

**Recommended: 0.01° in float32.** It has the smallest rim, so a run reads the fewest pixels again. Its counts are as fast as or faster than the larger sizes. It costs the most storage, about $0.20 a month at $0.023 per GB, which is small. A finer reverse index also names fewer places for a changed cell.

Laptop runs on 19 December 2026:

| Command | Time | Peak memory |
| --- | ---: | ---: |
| `fetch` (78,494,794 bytes kept) | 557.5 s, then 62.7 s for the South Africa copy again | — |
| `cropland` | 198.7 s | 3,046,359,040 B |
| `windows` | 180.6 s | 2,028,634,112 B |

The fetch read under 1 GB from the `EU` bucket, under $0.12 of internet egress. Most of it was Hansen's one-row strips across each 10° tile. The v1 check read the v1 raster's South Africa box once more (about 39 MB).

### Expected global cost

This is an estimate for approval. It is not a record. It uses the 0.01° cell, spot `e2-standard-2` at $0.049 a machine-hour with disk and address ([billing check](../tiles/README.md#billing-check)), and $0.02 a GiB to read or write `nature-watch-bucket` from `europe-west1`. A Batch vCPU is taken as half as fast as the laptop. The 32 CPU and 8 external address quotas allow at most 8 `e2-standard-2` tasks with addresses at once, or 16 without.

**Task 04, the tally COGs.**

- **Read:** every sprout once, about 112 GB (104 GiB): cropland 2015–2024 about 25 GB, Hansen 68.1 GB, Buildings v2 7.7 GB and the threat sprouts about 11 GB. That is $2.08.
- **Compute:** the windows tally at 1.5e-4 s per km² for all columns. Over about 300 million km² of 10° blocks with data, that is about 13 laptop-hours, or about 13 `e2-standard-2` machine-hours: $0.64.
- **Write:** 8–17 GB, $0.16–0.32.
- **Storage:** $0.19–0.38 a month.
- **Total:** about $3, within $4. The wall time is about 1–2 hours with 8 tasks.

**Task 05, the covers and the reverse index.** There are 51,004 eligible boundaries under the cap: 153,714,175 vertices and 10,544,992 km of perimeter, with 807 ecoregions covering 122 million of the 148.6 million km². Covers take 0.05 ms per perimeter km, about 10 minutes, plus reading the shapes: under one machine-hour, under $0.05. The covers hold about 150 million cell rows, about 150–300 MB of Parquet, and the index about as much. That is under $0.02 a month.

**Task 05, the first run.**

- **Count:** 0.15 ms per perimeter km per column in the windows. For 21 columns that is about 9 laptop-hours, or about 9 machine-hours: $0.45. This is an upper bound, because the sample works out each rim cell's pixel coverage again for every column. A run can work it out once and use it for all 21.
- **Read:** the tallies, 8–17 GB ($0.16–0.32), and the sprout blocks under the rims. Ecoregions cover all land, so that can approach one full read, up to $2.08. Running the places in block order reads each block once.
- **Total:** about $1–3.

**The database.** 87 bands for each of 51,004 places is about 4.4 million `place_stats` values. Today's rows take about 500 bytes each with their indexes (2,823 rows in 1,408 kB), which comes to about 2.2 GB. The database is 4,169 MB now. Task 05 chooses which values are stored, for example whether a percent and a valid coverage are stored or derived.

The user approved the 0.01° float32 cell and these figures on 19 December 2026. Task 04 writes the tallies.

## Tally COGs (Stats Ledger task 04)

`tallies.py` writes the tallies of every ledger column on Batch, at 0.01° in float32, with the code of the ledger sample (`ledger.tally` and `ledger.write_tally`).

- **Objects.** Each column is under `gs://nature-watch-bucket/tallies/<column>/0.01/v1/`: one COG per 10° block (`blocks/<block>.tif`, named by its south-west corner, 1,000 × 1,000 cells, one named band per ledger band, in km²), a record per block (`blocks/<block>.json`, with each band's total in float64), `<column>.vrt` over the global 0.01° grid, and `tally.json` (sources, bands and what each sums, cell, corrections snapshot, code commit, blocks, totals).
- **Blocks.** A column has the blocks its sprout VRT reaches, and Hansen those with a `lossyear` tile. A block whose bands are all 0 writes only its record. The VRT has no nodata, so a block without a COG reads as 0.
- **Reading.** A block reads each sprout through a block-sized VRT of the sprout's VRT. Where the sprout does not reach, a sprout with nodata reads as nodata, and one without reads as 0.
- **Bands.** A kind column (one band per kind) and Hansen (one band per loss year at 10% cover) give each pixel the index of the one band it counts, and `ledger.sorted_cells` sums the cells in one pass. Other columns compute each band in turn. Both give the same sums (`test_the_one_pass_tally_equals_the_band_by_band_tally`).
- **Corrections.** Cropland applies the `remove` corrections of its year from the snapshot that its `-v4` recipe names, as the tiles do. Mines applies every approved correction from the snapshot that `mines-2026-10-v1.yaml` names, whatever its years, because band `any` has no year. A pixel whose centre is inside an `add` is a mine, and one inside a `remove` is not. Where both meet, `remove` wins. The mines tiles do not apply corrections yet.

The mines snapshot `corrections/mines/2026-12-19/corrections.geojson` (2,653 bytes) holds the four approved `mines` corrections of 19 December 2026: two removals near Kruger, the sand mine at 35.26° E, 15.01° S, and the mine of 2026 at 24.41° E, 8.12° N (59.1 km²).

### Run

```bash
.venv/bin/python -m pytest stats/test_tallies.py
python stats/tallies.py plan                    # blocks a column, from the sprout VRTs and the Hansen listing
python stats/tallies.py submit --pilot          # five blocks into scratch; add --approved to submit
python stats/tallies.py pilotcheck              # the pilot against the laptop windows of the ledger sample
python stats/tallies.py submit                  # every block; add --approved to submit
python stats/tallies.py records                 # totals of the records written so far
python stats/tallies.py collect                 # each column's VRT and tally.json
python stats/tallies.py check                   # the window cells through each column's VRT
```

Each task installs `stats/requirements.txt` and `cookbook/requirements.txt` on `ghcr.io/osgeo/gdal:ubuntu-small-3.11.4`. A rerun skips a block whose record is written. The plan is 398 blocks and 5,359 column blocks in 40 tasks, on spot `n2-standard-2`, 8 at a time: `europe-west1` allows 8 external addresses.

The image's numpy is 1.26.4, and the pyarrow that pip installs needs numpy 2, so `ledger.write_cover` (Parquet) does not run in this image. The tallies do not use it. Task 05 writes covers and needs another image or pinned pyarrow.

### Pilot

Five blocks (E030S30, E030S20, E030S10, E000N00, E020N00), 105 column blocks, one task:

| Job | Code | Result |
| --- | --- | --- |
| `tallies-001-v1-pilot-202612190917` | 2ea09ba | failed in 2 min: `yaml` was not installed (it is in `cookbook/requirements.txt`) |
| `tallies-001-v1-pilot-202612190925` | 97cc7d3 | 3,304 s; 105 column blocks, 219,160,724 bytes; sums 3,238 s, longest 207 s; peak 1.77 GB. Check passed. Scaled to the full plan: 48 task-hours, about $4.2–4.9, over the $4 approved, so the kind and Hansen bands moved to one pass |
| `tallies-001-v1-pilot-202612191258` | 7286efa | 1,377 s; 105 column blocks, 219,160,730 bytes; sums 1,327 s (Hansen 990 → 196 s, oil and gas sites 354 → 48 s); peak 1.77 GB. Totals within 2e-15 of the run before; check passed (4,350,000 cells, the 2026 mine's 31 cells, the records). Scaled to the full plan: 19 task-hours, 11.8 GB, about $3.1–3.4 |

The first check of the third pilot stopped on a short HTTP read of a Hansen COG that is whole in the bucket. The checks now retry reads (`GDAL_HTTP_MAX_RETRY`).

### Full run

`tallies-001-v1-202612191413`, code 8edcc6a: 40 tasks, 398 blocks, 5,359 column blocks, submitted 19 December 2026 at 14:15 UTC, ran 9,640 s. 38 tasks succeeded. Tasks 7 and 15 failed on their first upload (`gdal.MkdirRecursive` in the bucket: unknown error), so 245 column blocks of 16 blocks had no record. Uploads now retry.

`tallies-001-v1-rerun-202612191917`, code 9f28640: task groups 7 and 15 (`submit --groups 7,15`), 1,695 s. It skipped the blocks already written and wrote the rest.

| | |
| --- | --- |
| Blocks | 5,359 records of 5,359 column blocks, each with a COG except 20 Hansen blocks with no loss at 10% cover |
| Bytes | 4,719,575,401 under `tallies/`: Hansen 1,950,942,870, roads 437,837,872, Buildings 309,988,903, each cropland year 175,599,082–185,730,922, the other threat columns 7,688,651–81,129,851 |
| Time | 72,202 s summed over the blocks (20.1 hours). The tasks ran 19.78 hours in the first job (longest 36 min) and 0.94 hours in the rerun |
| Peak memory | 2,385,866,752 bytes in any block |
| Check | `collect` wrote every column's VRT and `tally.json` on 20 December 2026. `check`: 4,350,000 window cells through the VRTs, 0 failures; the 2026 mine's 31 cells, 0 failures |
| Cost | About 21.5 machine-hours of spot `n2-standard-2` with start-up, about $0.75–1.05. Reading the sprouts from the `EU` bucket about $2.08 and writing 4.7 GB about $0.09. The three pilots about $0.25. About $3.2–3.5 in all, under the $4 approved. Rates as in the task 03 estimate, not a billing export. Storage about $0.11 a month at $0.023 per GB |

The pilot objects and code in `gs://nature-watch-bucket/scratch/tallies/`, 220,316,791 bytes, were deleted afterwards.

## Ledger run (Stats Ledger task 05)

`run.py` counts every ledger column for the current, eligible boundaries of published places under the vertex cap, and loads them into `place_stats`, with the method `area-weighted-ledger-v1` that the app's migration `20261220110000_ledger_stats.sql` registers.

- **Selection.** `select` reads the boundaries read-only through the app's Supabase CLI: current, `eligible`, on a published place, with a latest `vertex_count` finding at or under the cap of 100,000. The run's `selection` records it.
- **Count.** Boundaries go into groups in 10° block order. For each boundary, the cells wholly inside are summed from the column VRTs of the tallies, and the rim cells are counted at full resolution. Each rim window (at most 10 × 10 cells) gets its pixel coverage from exactextract once, and every column reads its pixels under that coverage, so the result equals `ledger.ledger_count` column by column (`test_one_rim_coverage_for_every_column_equals_the_ledger_count`). A task reads the sprouts through block-sized VRTs, as `tallies.py` does, with the cropland and mines corrections. A boundary that fails, or has no polygon, is an issue in the group's record, and the rest of the group is counted.
- **Objects.** Each group writes `counts/<group>.parquet` (boundary, column, band, km² in float64) and `groups/<group>.json` under `scratch/ledger-run/<run>/`, its covers to `covers/0.01/v1/boundaries/<run>-<group>.parquet` (boundary, version, cell row and column on the 0.01° grid, rim), and the reverse index to `covers/0.01/v1/index/<block>/<run>-<group>.parquet` (the same cells, by 10° block, sorted by cell). `collect` writes `covers/0.01/v1/covers.json`, the boundaries covered and their files. A rerun skips a group whose record is written.
- **Load.** One Batch task reads the database URL from secret `naturewatch-facts-database-url`. It refuses unless the 21 sprouts, the 45 stats and the method are registered. In one transaction it inserts one `stat_runs` row a column, every band as a `place_stats` row by `COPY` (zeros kept, nothing derived), each issue in `stat_run_issues` for every run, and a `stat_selections` row for every stat and period. It removes the 2024 selections of the stored `crops_percent` and `valid_coverage` of the 22 October run, whose rows stay. The runs end `succeeded`, or `partial` when there are issues.
- **Image.** The tasks run on `ghcr.io/osgeo/gdal:ubuntu-small-3.11.4` with `pyarrow==15.0.2`, the last that works with the image's numpy 1.26.

### Run

```bash
.venv/bin/python -m pytest stats/test_run.py
python stats/run.py select [--pilot]                 # read-only; the pilot takes the 941 places of 22 October
python stats/run.py submit [--pilot] --approved      # the counts and covers
python stats/run.py submit [--pilot] --check --approved   # 20 direct full-resolution counts and 5 per-column rim passes
python stats/run.py records [--pilot]
python stats/run.py pilotcheck                       # cropland 2024 against task 03, and the check places
python stats/run.py check                            # the full run against its check places
python stats/run.py collect                          # covers.json
python stats/run.py submit --load --approved         # the hosted database, after the go-ahead
```

### Pilot

The 941 places of the 22 October run (915 conservation areas, 23 Ramsar sites, 3 World Heritage Sites), one task, code 2344c7d, submitted 20 December 2026:

- `ledger-001-pilot-count-202612201008`: the counts and covers, into `gs://nature-watch-bucket/scratch/ledger-run/ledger-001-pilot/`.
- `ledger-001-pilot-check-202612201010`: direct counts of 20 places, smallest to Kruger, and the per-column rim pass of the 5 largest.

Status: `gcloud batch jobs describe <job> --location=europe-west1 --project=nature-watch-387210`. Cancel: `gcloud batch jobs delete <job> --location=europe-west1 --project=nature-watch-387210`.

Both succeeded. The count job ran 1,760 s, 1,718 s of it counting; peak memory 3.66 GB. The check job ran 328 s.

- **Counts.** 941 of 941 boundaries, no issues, 87 rows each (81,867). Counts 209,461 bytes, covers 231,519, index 170,110. Rim 110,552,000 pixels.
- **`pilotcheck`.** Cropland 2024 matches task 03's corrected 0.01° counts for all 941 places. The 24 checked places (20 direct counts, 5 rim passes) agree in every column and band.
- **Scaled to the full run.** The full selection has 50,990 boundaries with 10.54 million km of perimeter, 167 times the pilot's 62,989 km. Scaled by perimeter, the count takes about 80 task-hours, 4 times the approved estimate, and about 10 hours with 8 tasks at once. That is about $2.8–3.9 in machine time at task 04's rates. Reading the sprouts under the rims adds up to $2.1, for about $3.4–6.0 in all. That can go over the $4 approved, so the full run waits.

**Profile.** On the laptop, 30 of the pilot places took 494 s, and 338 s a second time with every read already fetched. Nearly all of it was reading the sprouts under the rims; the covers and exactextract took under a second. Two causes:

- Hansen's GeoTIFFs are strips one row high and 10° wide. Every rim window read its rows whole, about 32 MB for 400 × 400 pixels. Hansen now reads 1° bands of whole rows once, keeps 3 bands in memory, and closes its files, which frees their strips from GDAL's cache.
- With the strips in it, the 1 GB GDAL cache dropped the other columns' tiles before nearby places read them again. The cache is now 2.5 GB. With both changes the second pass of the 30 places read the other 20 columns in 0.1 s.

The places in a block now go north to south, so a task reads each Hansen band once, and a counted place keeps only its cells, not its rim shapes.

`ledger-001-pilot-count-202612201646`, code e7a2f77, counts the 941 places again into the same prefix. The first pilot's counts and covers there were deleted, and its check results were kept.

It succeeded with the same results: 941 places, no issues, 87 rows each; cropland 2024 matches task 03 for all 941, and the 24 checked places agree. But it counted in 1,744 s, no faster, with peak memory 4.46 GB. On Batch, in the bucket's region, reading again is cheap, so the strips and the cache were not what held it back. About 120,000 small reads, one after another, each wait about 14 ms on the bucket.

The columns of a place now read at once in 8 threads. Each column has its own files. On the laptop, the 30 places took 298 s instead of 582 s. The group record now gives the seconds spent on the covers and on each column (`part_seconds`).

`ledger-001-pilot-count-202612201757`, code db681ba, counts the 941 places a third time into the same prefix. The second pilot's counts and covers there were deleted.

It succeeded in 780 s, counting in 734 s, 2.4 times faster, with the same results: 941 places, no issues, 87 rows each; cropland 2024 matches task 03 for all 941, and the 24 checked places agree. Peak memory was 5.94 GB of the machine's 8 GB. Summed over the threads, Hansen took 331 s, each other column 58–95 s, and the covers 29 s. Hansen sets the pace: its 1° bands are about 320 MB each to read.

**Scaled to the full run** by perimeter (167 times the pilot): about 34 task-hours of counting, about 38 machine-hours with start-up, and 4.5–5 hours with 8 tasks at once. That is about $1.3–1.9 of spot `n2-standard-2` at task 04's rates. Reading Hansen's bands once for each task that reaches them is about 1–1.5 times Hansen's 68 GB, $1.3–1.9 at $0.02 a GiB, and the other sprouts under the rims and the tallies under $0.3. About $2.9–4.1 in all.

The user approved the full run up to $4.5 on 21 December 2026.

### Full run

`ledger-001-count-202612210554`, code 06f85c5: 64 tasks of 1,444–1,501 weight, 50,990 boundaries (selected 20 December 2026), 8 at a time, submitted 21 December 2026 at 05:55 UTC. Output: `gs://nature-watch-bucket/scratch/ledger-run/ledger-001/` (counts and group records) and `gs://nature-watch-bucket/covers/0.01/v1/` (covers and index). The check (`submit --check`) goes after it: the count's 8 machines use the 8 external addresses.

Status: `gcloud batch jobs describe ledger-001-count-202612210554 --location=europe-west1 --project=nature-watch-387210`. Cancel: `gcloud batch jobs delete ledger-001-count-202612210554 --location=europe-west1 --project=nature-watch-387210`. The job ran 9,057 s and failed: 37 tasks succeeded and 27 failed. Eleven were killed for memory (exit 137), and 16 stopped reporting to Batch (50002), as a machine out of memory does. The 37 groups counted 23,278 boundaries with no issues, in 189–2,235 s each (median 616 s), and peaked at 4.65–7.35 GB of the 8 GB.

`ledger-001-count-rerun-202612211351`, code acf49a0 (the count unchanged): the 27 groups, 27,712 boundaries, on spot `n2-highmem-2` (16 GB), 8 at a time, under their own group names. Status: `gcloud batch jobs describe ledger-001-count-rerun-202612211351 --location=europe-west1 --project=nature-watch-387210`. Cancel: `gcloud batch jobs delete ledger-001-count-rerun-202612211351 --location=europe-west1 --project=nature-watch-387210`. A later rerun: `submit --groups 3,7 --approved`; a group with a record is skipped.

The rerun ran 9,218 s and succeeded: all 27 tasks, 3,408–3,675 s for the slowest, 60,430 task-seconds in all, peaking at up to 14.87 GB of the 16 GB. With it, `records` gives 64 of 64 groups, 50,989 of 50,990 boundaries counted, 4,436,043 rows, 88,535 task-seconds. Counts 15.3 MB, covers 52.1 MB, index 34.4 MB; rim 22.4 billion pixels. One issue: the Transantarctic Mountains tundra ecoregion reaches 180° E exactly, and its covers asked for block `E180S90`, one past the grid's east edge.

`ledger-001-check-202612211654`: the check places, submitted 21 December 2026 at 16:54 UTC. Status: `gcloud batch jobs describe ledger-001-check-202612211654 --location=europe-west1 --project=nature-watch-387210`. Cancel: `gcloud batch jobs delete ledger-001-check-202612211654 --location=europe-west1 --project=nature-watch-387210`.

Its east edge is stored as 180.0000000000001, so the covers cut a sliver piece past 180°. The pieces are now clipped to the world (code after acf49a0), which keeps the place's cells inside the grid. This run keeps the place as its one issue: the load writes it to `stat_run_issues` for each of the 21 runs, and `collect` leaves it out of `covers.json`, so a later run counts it.

The check job ran 1,016 s and succeeded. `check`: the 25 checked places (20 direct counts, 5 rim passes) agree in every column and band, and each of the 50,989 counted boundaries has 87 rows. `collect` wrote `covers.json` with the 50,989 boundaries.

**Load.** The app migration `20261220110000_ledger_stats.sql` was applied to the hosted database on 21 December 2026, at the user's go. `ledger-001-load-202612211740` loads the rows, submitted 21 December 2026 at 17:40 UTC. Status: `gcloud batch jobs describe ledger-001-load-202612211740 --location=europe-west1 --project=nature-watch-387210`. Cancel: `gcloud batch jobs delete ledger-001-load-202612211740 --location=europe-west1 --project=nature-watch-387210`; the load is one transaction, so a cancelled load leaves nothing.

The load ran 2,608 s and succeeded: 4,436,043 rows in 21 `partial` runs, the one issue in each, 87 selections. `place_stats` is 823 MB of rows and 1,300 MB of indexes; the database grew from 4,381 MB to 6,300 MB of its 16 GB.

Then the places list timed out on both Fly apps. `place_crops_percent` read the 2024 percent of 51,000 places through `place_stats_selected`: the load writes a place's 87 rows together, so one stat's rows lie on about 52,000 pages, read twice a call (69 s; the anonymous role stops at 3 s). On 22 December 2026 the 2024 cropland selections went back to `cropland-2024-v1` (941 places), which restored the list. The app migration `20261223100000_crops_percent_materialized.sql` makes `place_crops_percent` a materialized view, and the load now calls `refresh_place_crops_percent()` after it sets the selections.

Selecting the ledger again showed the profile's read timing out too: filtered by place, `place_stats_preferred` still worked out every place's 2024 cropland. The selections went back once more, and `20261223110000_stats_by_place.sql` keys the latest value by place and adds an index by place. On 22 December 2026 the ledger was selected for 2024 cropland again and `place_crops_percent` refreshed (about 72 s, 50,989 places). As `anon`, warm: the list's `place_window` 0.7–1.2 s, `place_window_count` 0.16 s, `place_rank` 0.75 s, `place_filter_stats` 0.9–1.1 s, `place_extent` 1.2 s, the view 8 ms, and the profile's cropland read under 4 ms. The first `place_window` call after the refresh went past the 3 s limit: the refresh reads about 800 MB and pushes the list's tables out of the cache.

### Cost of the run

| | |
| --- | --- |
| Machines | First count job at most 20.1 machine-hours of spot `n2-standard-2` (8 machines, 9,057 s), $0.70–0.98. Rerun about 18.6 machine-hours of spot `n2-highmem-2` (60,430 task-seconds plus start-up), $0.87–1.23. Check and load about 1 machine-hour, under $0.05. The three pilots and their checks about 2 machine-hours, about $0.10. About $1.7–2.4 |
| Reads | 1,477 GiB sent by `nature-watch-bucket` on 20–21 December 2026, by the bucket's `network/sent_bytes_count` in Cloud Monitoring: 26 GiB on 20 December (the pilots), 1,451 GiB on 21 December (the count, the rerun, the check and the load, hour by hour with the jobs). At $0.02 a GiB, about $29.5 |
| In all | About $31, against the $4–4.5 approved. Rates as in the task 03 estimate, not a billing export: the billing console for 20–21 December gives the real figure |
| Storage | Covers 52 MB, index 34 MB, `covers.json`: under $0.01 a month. The database grew from 4,381 MB to 6,300 MB |

**Why the reads were 15–20 times the estimate.** Each task reads Hansen in 1° bands of whole rows, about 320 MB each, and keeps 3 bands. Its places run north to south inside a block, but a large place reaches back to bands already dropped, and the failed tasks of the first job read again in the rerun. The estimate scaled Hansen's 68 GB, not what the pilot read: the pilots read about 8.7 GiB each, and scaled by perimeter (167 times) that is about 1,450 GiB, what the run read. A later run measures the pilot's bytes read before it is priced.

The pilot's scratch objects under `scratch/ledger-run/ledger-001-pilot/` were deleted on 22 December 2026. The full run's counts and group records stay under `scratch/ledger-run/ledger-001/`.

## Dominant pressure (task 07)

`--columns pressure` runs the same commands on the 11 `pressure-<year>-v1` columns of the dominant-pressure sprout, as run `pressure-001`. It stores only non-zero rows: a counted place with no row for a class has 0 km² of it. It writes no covers, since task 05's run wrote them. Each group record now holds the bytes it read.

### Pilot

The 941 places of the task 05 pilot, selected again 23 December 2026, code fa077fb:

- `pressure-001-pilot-count-202612230716`: the counts, into `gs://nature-watch-bucket/scratch/ledger-run/pressure-001-pilot/`.
- `pressure-001-pilot-check-202612230719`: direct counts of 20 places and the rim pass of the 5 largest.

Status: `gcloud batch jobs describe <job> --location=europe-west1 --project=nature-watch-387210`. Cancel: `gcloud batch jobs delete <job> --location=europe-west1 --project=nature-watch-387210`. Then `python stats/run.py pilotcheck --columns pressure`.

Both succeeded on 23 December 2026: the count ran 399 s (355 s counting), the check 243 s.

- **Counts.** 941 of 941 boundaries, no issues. 59,499 non-zero rows of the 144,914 a place-year-class grid would hold (41%), 63 a place. Counts 208,223 bytes. Read 700,502,192 bytes. Rim 110,552,000 pixels.
- **`pilotcheck --columns pressure`.** The 24 checked places (20 direct counts, 5 rim passes) agree in every year and class. Every place's classes sum to the same area in all 11 years.
- **Memory.** Peak 7.59 GB, over the task's 7,000 MiB and near the machine's 8 GB; task 05's pilot peaked at 4.46 GB. The 1 GB `/vsicurl/` cache and the 11 handles on one pixel-interleaved sprout added the difference.
- **Scaled to the full run** by perimeter (167 times the pilot): about 16.5 task-hours, about $0.9 with start-up; about 117 GB read, about $2.2; **about $3.1**, over the $0.8–1.5 estimated in the task file. About 3.2 million rows.

**Shared read.** Code 07a6625 reads each rim window once for all 11 years, through one block VRT of the whole sprout and one file handle a thread (`YearsReader`), and sums every year's classes from that read; the interior still comes from each year's tally. The GDAL cache is 1 GB and the `/vsicurl/` cache 256 MB for a pressure run. The first pilot's counts and record were deleted from scratch, kept locally in `data/ledger-run/pressure-001-pilot/first/`, and its check results kept.

- `pressure-001-pilot-count-202612230813`: the 941 places again, into the same prefix.

It succeeded: 268 s, 224.5 s counting (355 s before). Peak memory 4.96 GB (7.59 GB before). Read 506,042,263 bytes (700,502,192 before). `pilotcheck --columns pressure` passed again: 941 places, no issues, 59,499 rows, the 24 checked places agree, every place's years sum to the same area. Against the first pilot's counts: the same 59,499 keys, values within 1.6e-11 km².

**Scaled to the full run** by perimeter (167 times): about 10.4 task-hours, about $0.6 with start-up; about 85 GB read, about $1.6; **about $2.2**, over the $0.8–1.5 in the task file.

### Full count

`pressure-001-count-202612230828`, code e906a5a, submitted 23 December 2026: the 50,990 boundaries of the current selection (selected again that day) in 64 groups, into `gs://nature-watch-bucket/scratch/ledger-run/pressure-001/`. Spot `n2-highmem-2` (16 GB), since task 05's large ecoregion rims needed it, 8 at a time; each task at most an hour and one retry. Expected about $2.2–2.3.

Status: `gcloud batch jobs describe pressure-001-count-202612230828 --location=europe-west1 --project=nature-watch-387210`. Cancel: `gcloud batch jobs delete pressure-001-count-202612230828 --location=europe-west1 --project=nature-watch-387210`. A group that fails: `submit --columns pressure --groups <i,…> --approved`; a group with a record is skipped. Then `records --columns pressure`.

It succeeded in 5,203 s, all 64 tasks, no retries needed: 50,990 of 50,990 boundaries counted, no issues. 3,666,770 rows; counts 14.8 MB. 35,509 task-seconds, the longest group 1,622 s; peak memory 11.4 GB of the 16 GB. Rim 22.7 billion pixels.

- **Read 179,989,684,241 bytes**, about twice the 85 GB scaled from the pilot. The rim was 205 times the pilot's, not 167, and read 7.9 bytes a rim pixel against the pilot's 4.6: the pilot's South African places sit close together and share tiles; the rest of the world's places mostly do not.
- **Cost:** about 15 machine-hours of spot `n2-highmem-2` with start-up, $0.7–1.0; reads $3.35; **about $4.1–4.4**, against the $2.2–2.3 expected.
- **Database, 23 December 2026:** 6.57 GB in all; `place_stats` 2.39 GB for 4,438,866 rows, 563 bytes a row. The 3.67 million rows add about 2.1 GB, to about 8.6 GB.

**Check, 23 December 2026.** `pressure-001-check-202612231003` (direct counts only; the pilot's rim passes agreed, and an ecoregion's rim read once a year costs about $0.2) ran 145 s. `check --columns pressure`: the 20 places agree in every year and class. Over all 50,990 places, a place's classes sum to the same area in all 11 years within 3.3e-6 of it (the largest spread 0.30 km², float32 tallies). 27 counted places have no rows: their ground is wholly outside Hansen's land and water.

### Load

The app migration `20261223120000_dominant_pressure.sql` was applied to the hosted database on 23 December 2026 (`supabase db push --linked`, dry run first): 11 sprouts, 154 sprout sources, 14 stats. `pressure-001-load-202612231017`, one task, then writes the 3,666,770 rows in one transaction, one stat run a year, and selects the 14 stats in each year.

Status: `gcloud batch jobs describe pressure-001-load-202612231017 --location=europe-west1 --project=nature-watch-387210`. Cancel: `gcloud batch jobs delete pressure-001-load-202612231017 --location=europe-west1 --project=nature-watch-387210`. Its log ends with the runs, rows written and rows stored.

It succeeded in 3,096 s. In the hosted database: 11 stat runs `succeeded`, each over 50,990 boundaries, with 332,118 (2015) to 335,548 (2025) rows, 3,666,770 in all, as written; no issues; 154 selections (14 stats × 11 years). The database went from 6.57 GB to 8.72 GB, `place_stats` from 2.39 GB to 4.54 GB.

Since Stats Ledger task 10 a pressure load ends by calling `refresh_place_intact_percent()`, as the ledger load calls `refresh_place_crops_percent()`: the places list reads each place's Intact percent from that materialized view (app migration `20261224110000_intact_filter.sql`). The load above ran before it; the migration built the view.

The pilot's scratch objects under `scratch/ledger-run/pressure-001-pilot/` were deleted on 23 December 2026. The full run's counts and group records stay under `scratch/ledger-run/pressure-001/`.

## Sweep (Central African Units task 03)

`--sweep` runs the same commands as run `<columns>-002`: the boundaries the first run would select that `covers.json` does not hold yet. The pressure sweep counts the ledger sweep's boundaries. A sweep plan has one task for every 300 of `boundary_weight`, at most 8. Its check takes 20 direct counts and the rim pass of the 5 largest, as a pilot's does. `collect --sweep` adds its boundaries to `covers.json` and keeps every entry there. A sweep's load leaves the selections as they are, since it counts with the selected sprouts and method.

```bash
python stats/run.py select --sweep [--pilot] [--columns pressure]
python stats/run.py submit --sweep [--pilot] [--check] [--columns pressure] --approved
python stats/run.py pilotcheck --sweep [--columns pressure]
python stats/run.py collect --sweep
python stats/run.py submit --sweep --load [--columns pressure] --approved
```

**Selection, 24 December 2026:** 148 boundaries, about 72,300 km of perimeter. They are the 141 `car-sdat-2026` and 6 `ssd-nuf-nord-ubangi` units of Central African Units task 02, and the Transantarctic Mountains tundra, task 05's one issue. `covers.json` held 50,989. The pilot is the 6 Nord-Ubangi units (4,179 km).

### Pilot

Code 2300928, submitted 24 December 2026:

- `ledger-002-pilot-count-202612240905` and `ledger-002-pilot-check-202612240907`, into `gs://nature-watch-bucket/scratch/ledger-run/ledger-002-pilot/`.
- `pressure-002-pilot-count-202612240910` and `pressure-002-pilot-check-202612240912`, into `gs://nature-watch-bucket/scratch/ledger-run/pressure-002-pilot/`.

Status: `gcloud batch jobs describe <job> --location=europe-west1 --project=nature-watch-387210`. Cancel: `gcloud batch jobs delete <job> --location=europe-west1 --project=nature-watch-387210`. Then `pilotcheck --sweep` and `records --sweep --pilot` for each column set.

All four succeeded on 24 December 2026.

| | Ledger | Pressure |
|---|---|---|
| Count job | 71 s, counting 31.5 s | 59 s, counting 11.3 s |
| Boundaries | 6 of 6, no issues, 87 rows each (522) | 6 of 6, no issues, 282 non-zero rows |
| Read (group record) | 285,868,935 bytes | 59,064,698 bytes |
| Peak memory | 2.76 GB | 1.60 GB |
| Rim | 7,201,600 pixels | the same |
| Check job | 136 s | 108 s |
| `pilotcheck --sweep` | 6 direct counts and 5 rim passes agree in every column and band | the same; every place's classes sum to the same area in all 11 years |

A sweep's `pilotcheck` skips the South Africa cropland comparison: its places are not in that sample.

**Price of the full sweep.** 72,312 km of perimeter is 17.3 times the pilot's 4,179 km. A world run reads about twice what a pilot scales to (task 07), so the reads are given from 1 to 2 times the scaled bytes:

- **Ledger reads:** 285.9 MB × 17.3 = 4.95 GB, so 4.6–9.2 GiB at $0.02 a GiB, about **$0.09–0.18**.
- **Pressure reads:** 59.1 MB × 17.3 = 1.02 GB, so 0.95–1.9 GiB, about **$0.02–0.04**.
- **Machines:** counting 31.5 s × 17.3 = 545 s and 11.3 s × 17.3 = 196 s. Each sweep is one task (weight 250) on spot `n2-highmem-2`, `maxRunDuration` 1,800 s, one retry, because Transantarctic Mountains tundra is an ecoregion. With start-up and the two checks, under 1 machine-hour, **under $0.05**.
- **Checks:** the ledger check reads the 5 largest rims again for each column, and the pressure check makes direct counts only. About **$0.02–0.05**.
- **In all: about $0.20–0.30.** Covers and index add about 0.3 MB of storage.

The user approved the full sweep, up to about $0.30, on 24 December 2026.

### Full sweep

Code e8077c2, submitted 24 December 2026: the 148 boundaries, one task each, spot `n2-highmem-2`, `maxRunDuration` 1,800 s, one retry.

- `ledger-002-count-202612240920`: counts into `gs://nature-watch-bucket/scratch/ledger-run/ledger-002/`, covers and index into `gs://nature-watch-bucket/covers/0.01/v1/` (`ledger-002-g0000`).
- `pressure-002-count-202612240923`: counts into `gs://nature-watch-bucket/scratch/ledger-run/pressure-002/`. It writes no covers.
- `ledger-002-check-202612240926`: 20 direct counts and the rim pass of the 5 largest.
- `pressure-002-check-202612240928`: 20 direct counts.

Status: `gcloud batch jobs describe <job> --location=europe-west1 --project=nature-watch-387210`. Cancel: `gcloud batch jobs delete <job> --location=europe-west1 --project=nature-watch-387210`. Then `records --sweep` and `check --sweep` for each column set, and `collect --sweep`.

All four succeeded on 24 December 2026:

| | Ledger | Pressure |
|---|---|---|
| Count job | 984 s, counting 715.5 s | 282 s, counting 243.5 s |
| Boundaries | 148 of 148, no issues, 87 rows each (12,876) | 148 of 148, no issues, 5,400 non-zero rows |
| Read (group record) | 8,704,811,314 bytes | 224,086,807 bytes |
| Peak memory | 10.6 GB of the 16 GB | 7.8 GB |
| Rim | 369,310,400 pixels | the same |
| Stored | counts 36,842 bytes, covers 440,074, index 272,923 | counts 29,212 bytes |
| Check job | 1,637 s | 210 s |
| `check --sweep` | the 20 direct counts and 5 rim passes agree | the 20 direct counts agree |

`collect --sweep` brought `covers.json` to 51,137 boundaries, 148 of them from `ledger-002`.

### Cost of the sweep

| | |
| --- | --- |
| Reads | 12.29 GiB sent by `nature-watch-bucket` between 09:00 and 10:05 UTC on 24 December 2026, by `network/sent_bytes_count` in Cloud Monitoring: about 0.7 GiB for the pilots (09:05–09:25) and about 11.6 GiB for the full sweep and its checks. At $0.02 a GiB, about $0.25 |
| Machines | The full sweep's four jobs ran 3,113 s, about 0.9 machine-hours of spot `n2-highmem-2`, and the pilots about 0.1. About $0.03–0.05 |
| In all | **About $0.28–0.30**, against the $0.20–0.30 approved. Rates as in the task 03 estimate, not a billing export |
| Storage | 0.8 MB of covers, index and counts |

The reads were 1.75 times the 4.95 GB scaled from the ledger pilot, within the 1–2 times allowed. The ledger check's rim passes read most of the 3 GiB after 09:35.

### Load of the sweep

Approved by the user on 24 December 2026. `ledger-002-load-202612241126` ran 143 s and `pressure-002-load-202612241132` ran 55 s, both succeeded. Status: `gcloud batch jobs describe <job> --location=europe-west1 --project=nature-watch-387210`. Each load is one transaction, so a cancelled load (`gcloud batch jobs delete <job> ...`) leaves nothing.

The hosted database holds 21 ledger runs with 87 rows for each of the 148 boundaries (12,876), and 11 pressure runs with 5,400 rows for 147 boundaries. Transantarctic Mountains tundra has no non-zero pressure class. A boundary's pressure classes sum to the same area in each year, to 2e-9. The selections stayed as they were. `place_crops_percent` was refreshed and holds the 147 contributed units. As `anon`, two `place_window` calls took 3.1 s cold after the refresh and 0.8 s warm, with 37,449 units.
