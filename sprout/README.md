# Sprout

How the pipelines fit together is [`docs/pipelines.md`](../docs/pipelines.md). This page is the cropland 2024 run.

Reads the South Africa clip named in the cookbook recipe, remaps it to the published classes, and writes one Cloud Optimized GeoTIFF plus a static STAC Collection and Item. The global recipe has no clip. That command mosaics the checked tiles instead. The recipe is the catalog. This script reads it and does not edit it. The STAC files are generated from the recipe. They are not a second catalog, and nothing in this release serves them through an API.

The sprout id is `cropland-2024-v1`. The published run is a Google Batch job in `europe-west1`, started by hand. There is no orchestrator in this release, and no GitHub workflow for this step. A later decision can add an orchestrator that submits jobs like this one. Batch deletes the virtual machine when the task ends.

## What the file contains

The clip's pixels are remapped with `sprout.from_seed`:

- `0` becomes `0` (not cropland)
- `100` becomes `1` (cropland)
- `255` stays `255` (nodata, including land outside South Africa)

Any other value stops the run. The grid stays `EPSG:4326` at `0.00025°`. The version from the sprout path, `v1`, is stored in the file. The class values are stored as `class_values` metadata (`cropland:1,not_cropland:0,nodata:255`) and in the STAC item. Nodata is 255.

Overviews use maximum. GDAL 3.11 cannot build a COG overview with that method, so the job warps each level with `max` and copies those levels into the COG. Nodata is ignored, so one cropland pixel survives in a coarse cell, and a cell of only nodata stays nodata. Area counts use the full-resolution pixels.

## Run

```bash
pip install -r cookbook/requirements.txt
python -m pytest sprout cookbook seed
python sprout/cropland.py submit
```

`submit` enables the Batch API if needed, copies this script and the recipe to `gs://nature-watch-bucket/scratch/sprout/cropland-2024/`, and submits a job named with the sprout id. The machine is a spot `e2-standard-2` with a 30 GB disk. It uses the project's default compute service account, which is already an Editor, so no new account is created. The image is `ghcr.io/osgeo/gdal:ubuntu-small-3.11.4`.

The task reads the seed clip from the bucket, writes the COG and the two JSON files to `sprout.path`, then deletes the scratch copies. A laptop `run` refuses to do that work.

The objects are:

- `gs://nature-watch-bucket/sprouts/cropland/2024/v1/cropland-2024-zaf.tif`
- `gs://nature-watch-bucket/sprouts/cropland/2024/v1/collection.json`
- `gs://nature-watch-bucket/sprouts/cropland/2024/v1/cropland-2024-zaf.json`

The `.keep` marker in that prefix stays.

## Cost for this step

Run on 22 October 2026 as Batch job `sprout-cropland-2024-v1` in `europe-west1`. That job name is from the id this sprout had on that day. Spot `e2-standard-2`. The virtual machine was removed when the task ended. No virtual machine was left running.

The Python process took 317 seconds and peaked at 1,335,562,240 bytes. The Batch task ran for 321 seconds, including the image start. The COG is 39,337,060 bytes. With the two STAC files, the new objects are 39,340,059 bytes. The prefix total is 39,340,108 bytes, which includes the 49-byte `.keep` marker. The scratch copies were deleted.

Two earlier submits failed in a few seconds while the container was being mounted, before any raster was written. Compute for the successful task is under $0.01 at the spot price of about $0.04 an hour. Reading and writing about 37 MB in Europe is a fraction of a cent. Keeping the prefix is under $0.01 a month.

## cropland 2024 global

The first submit, uid `cropland-2024-v2-f7c0999b-b228-424f-80`, was queued at `2026-10-30T13:05:15Z` and failed at `2026-10-30T13:29:10Z`. It had read all 223 tiles. GDAL then stopped because the dataset pool was 2, which is below the worker thread count. No COG was written, and the virtual machine was removed.

Submitted again at `2026-10-30T15:06:21Z` as the same job name, uid `cropland-2024-v2-24c63baa-aeb6-4f88-b0`. The dataset pool was 239, one handle per tile plus the worker threads. Decoded pixels stay in the 512 MB cache.

That attempt did not finish inside the 12 hour limit. The checks, the mosaic (about 80 minutes), and all 12 maximum overviews took until `2026-10-30T21:10Z`. The COG write started at `21:46Z` and was at 75% at `03:02Z` on 31 October. Batch stopped the task at `03:07:26Z` with exit code 50005, which it reports as a timeout. It was not a spot interruption. Batch retried the task from the start on the same machine, and nothing from the first attempt was kept, because nothing is uploaded until the end.

The retry was at overview 1, 55%, at `06:34Z`. At the same pace its COG write would again have had about 5 hours before the limit at `15:08Z`, so it would have timed out at about the same point with no retries left. The job was cancelled on 31 October with `gcloud batch jobs delete`. No COG and no STAC file were written, no virtual machine was left running, and the sprout prefix is empty. The two runs used about 15.5 hours of compute and disk, about $1.45 at list prices.

What the run showed for a single global file: the whole task needs about 14 hours, the COG write alone about 7. A restart loses all of it. The next sprout run is per tile, as described under "Direction for later years".

`submit --recipe cookbook/recipes/cropland-2024-v2.yaml` reads `cookbook/recipes/cropland-2024-v2.yaml` and mosaics the 223 checked tiles under `gs://nature-watch-bucket/seeds/cropland/glad/2024/v2/`. A tile on the Storage Transfer host path is used when both copies exist. The flat file name is the 2024 copy. There is no country clip. A 10° tile the publisher does not offer stays nodata. `0` becomes `0` and `100` becomes `1`. Any other value stops the run before the COG is written. `gs://nature-watch-bucket/sprouts/cropland/2024/v1/cropland-2024-zaf.tif` is not a destination.

The mosaic places each tile from its own geotransform. The GLAD name is the northwest corner of a 10° tile, so the 223 names describe a window from 170°W to 180°E and from 70°N to 60°S. At `0.00025°` that window is 1,400,000 by 520,000 pixels. The 223 tiles cover 356,800,000,000 of those pixels. The rest of the window is nodata. Overviews stay maximum, with nodata ignored, the same as version 1.

The objects, once the job finishes, are:

- `gs://nature-watch-bucket/sprouts/cropland/2024/v2/cropland-2024.tif`
- `gs://nature-watch-bucket/sprouts/cropland/2024/v2/collection.json`
- `gs://nature-watch-bucket/sprouts/cropland/2024/v2/cropland-2024.json`

```bash
python sprout/cropland.py submit --recipe cookbook/recipes/cropland-2024-v2.yaml
```

The job id is `cropland-2024-v2`. It is a spot `e2-standard-4` in `europe-west1` with a 100 GB disk, a 12 GB memory limit, and a 12 hour limit. Batch deletes the virtual machine when the task ends. The task deletes `gs://nature-watch-bucket/scratch/sprout/cropland-2024-v2/`.

```bash
gcloud batch jobs describe cropland-2024-v2 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete cropland-2024-v2 --location=europe-west1 --project=nature-watch-387210
```

## Expected cost

Approved on 30 October 2026 for one run of a few hours. Both global runs failed, so this estimate did not hold. See the record above for the real timing.

The version 1 disk was 30 GB for a 39 MB COG. This job is sized from the global seed instead.

The seed is 5,289,882,209 bytes for 356,800,000,000 source pixels, about 15 bytes on disk for every 1,000 pixels. Remapping `0` and `100` to `0` and `1` keeps that pattern. Nodata blocks in the gaps compress to almost nothing. The COG, including maximum overviews, is expected to be about 6–12 GB. The working set is the remapped file, the overview files, and the COG together, about 30 GB. The 100 GB disk is there so a several-times-worse compression ratio still fits. If it does not, the task fails before upload.

One tile is 1.6 GB uncompressed. The process keeps two sources open and a 512 MB cache, on a machine with 16 GB of RAM. The request is 12 GB for the task.

Spot `e2-standard-4` is about $0.08 an hour. A 100 GB balanced disk is about $0.10 per GB-month, so a few hours of disk is a few cents. Reading the seed from the EU bucket costs $0.02 a GiB (see the billing check in [`tiles/README.md`](../tiles/README.md#billing-check)). Keeping a 12 GB COG is about $0.02 per GB-month, under $0.30 a month.

This estimate was too low on time. The run is expected to take 8–9 hours, not a few. One clean run is about $0.85. A spot interruption restarts the task from the tiles, because nothing is uploaded or saved before the end, so a retry would roughly double that to about $1.70.

## Direction for later years

Decided on 30 October 2026, while job `cropland-2024-v2` was running. This is not built. The version 2 global COG is written the way this page describes, because the job was already running and is past the steps that failed. The next sprout run changes as follows.

1. **One Sprout COG per geographic tile, not one global mosaic.** Each of the 223 seed tiles becomes its own COG at a path named from the recipe. The tiles already sit on whole-pixel offsets, which `mosaic_canvas` checks today.
2. **Sprout keeps the full-resolution classification only.** It remaps `0` and `100` to `0` and `1` and keeps nodata `255`. It does not decide how a map should be drawn, so it carries no maximum or `q3` overviews. By default a Sprout tile has no overviews. A different overview method needs its own decision.
3. **Resampling moves to the Tiles pipeline.** Tiles builds its own pyramid from the full-resolution pixels with the method chosen in task 04, `max` or `q3`. The recipe's `tiles.resampling` field is the only place that choice lives. Overviews written by a Sprout run must not set it by accident. A Warp that reads a Sprout overview takes a quartile of values that were already maximums.
4. **Stats and Tiles read a collection of Sprout COGs**, through a VRT or an explicit list. Stats only opens the tiles a place touches. Still to check: whether a VRT over `/vsigs/` paths in a private bucket works for both readers, and how STAC lists 223 assets.
5. **Resumable per tile.** One Batch task per tile, with capped parallelism. A task skips a tile whose output exists and is complete. Each tile writes to a final object name only when it is finished, since a GCS object is not visible until the upload completes. A manifest records bytes and a checksum per tile, so a rerun redoes only the missing or failed ones. The cost of a spot interruption becomes one tile, not the whole run.
6. **Benchmark compression before choosing it.** Compare DEFLATE with `PREDICTOR=2` and level 9, ZSTD, and LZW on a few representative tiles: one dense cropland tile, one mostly ocean tile, and one mixed. Record bytes stored, write time, and the time to read a place-sized window. The version 2 global run used DEFLATE at level 9 and is the reference. A format a reader cannot open, for example ZSTD in an older reader, counts against it.

The finest zoom is not the source pixel. At zoom 12 one 256-pixel tile pixel is about 38 m at the equator, and GLAD is 0.00025°, about 28 m. Keeping original pixels at the finest zoom needs a higher `max_zoom` in the recipe, such as 13. That is about four times the tiles, so it is an open decision for task 04.

Consequences for the version 2 tasks. Task 04's `max` against `q3` sample must be built from full-resolution pixels, not from the global COG's maximum overviews, or both samples will start from maximums. Stats is not affected, because it counts full-resolution pixels. Task 06 can read the global COG this year.

## Per-tile run (version 2)

Replaces the global mosaic. Built on branch `sprout/cropland-2024-v2-per-tile`. Not yet run.

Layout, from `cookbook/recipes/cropland-2024-v2.yaml`:

- `tiles/<seed tile name>.tif`: one COG per seed tile, full resolution, no overviews, DEFLATE level 6, no predictor, 512 blocks.
- `tiles/<seed tile name>.json`: a record of bytes, size, transform, counts, seconds and peak memory. It is written last, so a tile without a record is not finished.
- `cropland-2024.vrt`, `collection.json`, `cropland-2024.json`: the collection VRT and two static STAC files. They are written by `collect` once every tile has a record.

```bash
python sprout/cropland.py submit --recipe cookbook/recipes/cropland-2024-v2.yaml   # one Batch task per tile
python sprout/cropland.py collect --recipe cookbook/recipes/cropland-2024-v2.yaml --work data/sprout/collect
```

Resume. A task skips a tile whose record exists and whose COG size matches the record. A retry or a rerun redoes only the missing or failed tiles. Batch retries a task up to 3 times, and retries a spot preemption (exit 50001) separately. A failure costs one tile, not the run. Cancel and status commands are printed by `submit`.

### Compression benchmark

`sprout/benchmark_compression.py`, run on 31 October 2026 with GDAL 3.11.4 and 2 threads. It cuts a 5,000 × 5,000 window from the middle of three seed tiles and extrapolates to a whole tile (×64). The extrapolation is rough. For the dense tile it gives 70–80 MB where the seed tile is 68 MB.

| Codec | Dense `30N_080E` MB | Mixed `20S_020E` MB | Empty `00N_160E` MB | Dense write min |
| --- | --- | --- | --- | --- |
| deflate-9, no predictor | 69.7 | 22.8 | 1.9 | 3.4 |
| deflate-9 + predictor (global run) | 79.6 | 25.3 | 1.9 | 2.5 |
| deflate-6, no predictor | 80.9 | 25.8 | 1.9 | 0.4 |
| lzw, no predictor | 70.2 | 26.7 | 5.8 | 0.3 |
| zstd-15, no predictor | 76.5 | 23.3 | 0.3 | 0.8 |
| zstd-9, no predictor | 79.6 | 24.4 | 0.3 | 0.3 |
| deflate-6 + predictor | 91.4 | 28.6 | 1.9 | 0.4 |

Findings:

- The predictor makes these 0/1 tiles about 10% larger. The global run used it.
- Window reads took 10–20 ms for every codec, so read speed does not separate them.
- ZSTD is smaller on empty tiles and close to DEFLATE elsewhere, but an older reader may not open it. A GDAL reader is fine. Not chosen.
- Chosen after the pilot: DEFLATE level 6, no predictor. Level 9 is about 13% smaller but 5.3 times slower on the densest tile, and 13% of about 5 GB is a cent a month. Level 6 keeps a retried tile short.

### Pilot

A pilot is one Batch task on one seed tile. It times the copy, both counting passes, the compression at each level in `PILOT_LEVELS`, and the upload, on the machine a full run would use. It writes nothing to `tiles_path` and deletes what it uploads, so a later run still sees the tile as missing.

```bash
python sprout/cropland.py submit --recipe cookbook/recipes/cropland-2024-v2.yaml --pilot 30N_080E.tif
```

Run on 31 October 2026, on the densest seed tile, to replace the guess below with a measurement.

- job `sprout-cropland-2024-v2-pilot` in `europe-west1`, one spot `e2-standard-2` task, 30 GB disk, submitted 07:24 UTC
- output: none
- status: `gcloud batch jobs describe sprout-cropland-2024-v2-pilot --location=europe-west1 --project=nature-watch-387210`
- cancel: `gcloud batch jobs delete sprout-cropland-2024-v2-pilot --location=europe-west1 --project=nature-watch-387210`
- result: succeeded, 339 s from start to finish (queued 07:24:19Z, running 07:25:16Z, done 07:30:55Z). No machine left running, nothing written to `tiles_path`. Seed tile 67,761,486 bytes, copied in 1.4 s. Peak memory 739 MB of the 6 GB requested. Counts match the seed at both levels: 1,009,505,114 zeros and 590,494,886 ones.

| Level | COG bytes | Build s (checks, compress, recount) | Upload s |
| --- | --- | --- | --- |
| 6 | 62,888,963 | 52.6 | 1.3 |
| 9 | 54,794,031 | 278.6 | 1.2 |

Level 9 is 13% smaller and 5.3 times slower. The benchmark's 3.4 minute guess for level 9 was low; the measured time is 4.6 minutes.

### Expected cost (not measured)

Per tile: copy 5–68 MB, two counting passes over 1.6 Gpx, compress, upload. The pilot measured the densest tile at 53 s of build at level 6, so the worst case is about 223 minutes and the likely total is about 2 compute hours. On spot `e2-standard-2` at about $0.03–0.04 an hour that is under $0.10. With 20 tasks in parallel (the project quota is 24 VMs) the wall time is about 20–40 minutes. Disk is 30 GB per task, for hours. Reading the seed from the EU bucket costs $0.02 a GiB (see the billing check in [`tiles/README.md`](../tiles/README.md#billing-check)). The output is about 4–5 GB, about $0.10 a month.

A first run of one dense tile is the cheap way to replace the guess with a measurement. Nothing is submitted until the cost is approved.

### Downstream changes still needed

- Stats, `stats/cropland.py`: `require_sprout` expects one COG's layout metadata, and `window_limits` opens one raster. It must open the VRT, or only the tiles a place touches.
- Tiles, `tiles/cropland.py`: `materialize_sprout` copies one file. It must read the collection and build its own pyramid with the recipe's `tiles.resampling`.
- Tasks 04 to 06 in `docs/tasks/` in the app repo, and `docs/blueprint.md` in the app repo name `.../v2/cropland-2024.tif`.
- The global mosaic code in `sprout/cropland.py` (`mosaic_canvas`, `write_mosaic_sprout`) is superseded and left in place. Remove it once the per-tile run is accepted.
- Still to check: a VRT over private `/vsigs/` paths in both readers.

## Per-tile run record

First submit 31 October 2026 at 08:01 UTC asked for 32 tasks in parallel. The project allows 24 VMs at once in `europe-west1` (`QUOTA_FOR_INSTANCES`), so Batch could not start any task and the job sat in `QUEUED`. It was cancelled at about 08:10 UTC with no output and no cost. Parallelism is now 20.

Second submit, about 08:12 UTC: DEFLATE level 6, 20 tasks in parallel, up to 3 retries per tile.

- job `sprout-cropland-2024-v2`, 223 tasks, spot `e2-standard-2`, `europe-west1`
- output: `gs://nature-watch-bucket/sprouts/cropland/2024/v2/tiles/`
- status: `gcloud batch jobs describe sprout-cropland-2024-v2 --location=europe-west1 --project=nature-watch-387210 --format="yaml(status.state,status.taskGroups)"`
- cancel: `gcloud batch jobs delete sprout-cropland-2024-v2 --location=europe-west1 --project=nature-watch-387210`
- after it finishes: `python sprout/cropland.py collect --recipe cookbook/recipes/cropland-2024-v2.yaml`
- result: succeeded. All 223 tasks passed, job run duration 1,405 s (23.4 minutes), submitted about 08:12 UTC on 31 October 2026. No task needed a retry that failed, and no VM is left running.
- `collect` ran at the end: 223 records, 223 COGs.
  - COG bytes: 2,599,341,833 (2.6 GB). The seed is 5,289,882,209 bytes, so the sprout is about half the size.
  - Task seconds (checks, compress, recount): 8,600 s in total, 2.4 hours. Wall time per task is longer, with boot and copy.
  - Peak memory in any task: 752,549,888 bytes (0.75 GB of the 6 GB requested).
  - Pixels: 335,598,983,397 not cropland, 21,201,016,603 cropland, 356,800,000,000 in all, which equals 223 tiles of 1.6 Gpx. Cropland is 5.94% of the valid pixels.
  - Cost: under $0.10 at list prices (about 2.4 task hours plus boot on spot `e2-standard-2` and about 2.6 GB of storage at about $0.05 a month).
- Output: `gs://nature-watch-bucket/sprouts/cropland/2024/v2/cropland-2024.vrt`, `collection.json`, `cropland-2024.json`, and `tiles/` with 223 `.tif` and 223 `.json`.
- Spot check: the VRT is 1,400,000 × 520,000 pixels, origin −170, 70, pixel 0.00025°, nodata 255, version `v2`, class values `cropland:1,not_cropland:0,nodata:255`. A 2000 × 2000 window in `30N_080E` read through the VRT equals the seed tile remapped by hand. The window was read from a local copy of the VRT and two tiles, because GDAL on this laptop cannot read `/vsigs/` from this account. A read of the VRT over `/vsigs/` is still unchecked and is the first thing Facts and Tiles need.

## cropland 2015–2023 (Crop Years task 02)

The same per-tile run as 2024 version 2. `submit` runs at most 8 machines at once, and `--parallelism` lowers that.

```bash
python sprout/cropland.py submit  --recipe cookbook/recipes/cropland-2015-v4.yaml [--parallelism N]
python sprout/cropland.py collect --recipe cookbook/recipes/cropland-2015-v4.yaml
python sprout/compare_years.py 2015 2024
```

`compare_years.py` reads the tile records and compares cropland pixels between neighbouring years in its list. It flags a change above 5% for the world, or above 20% in a 10° tile with at least 10 million cropland pixels in either year. These are pixel counts, not areas.

**Laptop check, 16 December 2026.** `20S_030E` built from the publisher's file for three years. Each file had the recipe's grid and only the values 0 and 100. Cropland pixels: 28,999,676 in 2015, 30,763,583 in 2019, 31,622,047 in 2023, and 31,927,903 in the stored 2024 sprout.

## buildings 2023

`sprout/buildings.py` merges the two seeds of [`cookbook/recipes/buildings-2023-v1.yaml`](../cookbook/recipes/buildings-2023-v1.yaml) into sprout `buildings-2023-v1`. The seeds are described in [`seed/README.md`](../seed/README.md).

```bash
python sprout/buildings.py plan                                   # 488 blocks in 24 tasks
python sprout/buildings.py submit --pilot E000N20,E000N40 [--approved]
python sprout/buildings.py check --pilot                          # boxes in the pilot blocks
python sprout/buildings.py submit [--approved]                    # every block
python sprout/buildings.py records                                # totals from the records written so far
python sprout/buildings.py collect                                # the VRT and STAC files, after every block has a record
python sprout/buildings.py check                                  # the comparison boxes, read through the VRT
python -m pytest sprout buildings cookbook
```

**Blocks.** 488 blocks of 10°, named as the Google seed (`W010N00` is 10 W to 0, 0 to 10 N): the 145 Google blocks and every block that meets one of the 131 TEMPO mosaics. 343 are TEMPO only. Many of those are mostly sea, because a zoom 4 mosaic is 22.5° wide.

**Per block.** The task works in strips of 1,024 rows. For each strip it reads the Google block if there is one, and warps TEMPO band 1 from the mosaics that meet the block onto the sprout grid with `average` and source nodata −1, as `buildings/compare.py tempo_box` does, with 72 cells more on every side. A TEMPO cell is kept where a TEMPO cell within 72 cells either side, in a square, reaches 0.15. Otherwise it is 0. Google cells are not seeds. A cell takes Google where the Google seed is not 255, otherwise TEMPO, rounded to `share × 250`, otherwise share 255 and source 0. The block is written as a two-band COG (`share`, `source`), DEFLATE level 6, no predictor, 512 px blocks, no overviews, nodata 255, at `blocks/<block>.tif`, then its record `blocks/<block>.json`. A block with no cell from either source writes only the record. A rerun skips a block whose record exists and whose COG has the recorded size. A seed across the antimeridian or beyond 85.05° does not count, because the margin reads nothing there.

**Collect.** `buildings-2023.vrt` is the global grid, 1,440,000 × 720,000 cells. The share band's nodata is 255, so a block without a COG reads 255, and the source band has no nodata, so it reads 0. The STAC files are `collection.json` and `buildings-2023-v1.json`.

**Laptop check before the pilot, 18 November 2026.** TEMPO warped from the stored mosaics, read over HTTPS with the gcloud account's token, against the cached source-tile reads of task 01. Saint-Flour is the same to 7 × 10⁻⁹. Kansas differs in 14 of 60,168 cells, all on row 116, which is a zoom 11 tile seam: `compare.py` warped each source tile on its own, so a seam cell took only one tile's pixels, while the mosaic averages both. The sprout share after the seed rule is 0.6780 km² in Saint-Flour against 0.6779 from `tempo_kept`, and 0.0918 in Kansas against 0.0917.

### Pilot

Two blocks, approved with the task file for under $0.05: `E000N20` (Google's edge near 22.7° N, and the TEMPO noise at in-salah-south) and `E000N40` (TEMPO only, with Saint-Flour). Submitted 18 November 2026 at 13:29 UTC. One spot `e2-standard-2`, 50 GB `pd-standard` disk.

- job: `sprout-buildings-2023-v1-pilot-202611181329`, `europe-west1`
- output: `gs://nature-watch-bucket/scratch/sprout/buildings-2023-v1/pilot/`, `<block>.tif` and `<block>.json`
- status: `gcloud batch jobs describe sprout-buildings-2023-v1-pilot-202611181329 --location=europe-west1 --project=nature-watch-387210`
- cancel: `gcloud batch jobs delete sprout-buildings-2023-v1-pilot-202611181329 --location=europe-west1 --project=nature-watch-387210`
- records: `python sprout/buildings.py records --pilot`
- result: succeeded, run duration 757 s (13:30:35 to 13:43:13 UTC), first attempt. Batch deleted the machine when the task ended.

| Block | Bytes | Google cells | TEMPO cells | Built cells, Google / TEMPO | TEMPO cells the seed rule set to 0 | Seconds | Peak memory |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `E000N20` | 5,654,694 | 1,577,416,721 | 22,582,980 | 772,834 / 9,245 | 8,049 | 395.5 | 2,310,819,840 |
| `E000N40` | 157,629,895 | 0 | 1,170,625,384 | 0 / 145,962,137 | 792,534 | 357.0 | 2,666,610,688 |

- Header of `E000N20`: 40,000 × 40,000, origin 0°, 30° N, 0.00025°, EPSG:4326, two Byte bands `share` and `source`, nodata 255, DEFLATE, 512 px blocks, no overviews.
- `check --pilot`: in-salah-south is all Google (50,576 cells), 0.0001 km², and no TEMPO cell is shown. Its `ee_box.py` mean was not cached in task 01; the box's highest Google presence there was 0.16. Saint-Flour is all TEMPO, 0.6780 km² against 0.6779 from `tempo_kept`.
- **Google's edge is not near 22.7° N.** Google is the source for 98.6% of `E000N20`, up to 30° N, except a strip east of about 9.6° E. The 2023 tile index has footprints up to 37.9° N between 0° and 10° E, and the COGs read real values there: at 27° N 3° E and 25° N 5.87° E, no pixel is −99 and the highest presence is below 10⁻⁵. The parcel's 22.7° N edge, and task 04's window there, need correcting in the app repo.

### Expected cost of the full run, written 18 November 2026 before it

- **Work:** 488 blocks (145 with a Google seed, 343 TEMPO only) in 24 tasks of 18–23 blocks, 12 at a time (24 `E2_CPUS`). The pilot blocks took 357–396 s each. Every block warps its whole grid, even a mostly sea one, so take 375 s a block: about 51 task-hours, plus about 1 minute of start-up per task.
- **Wall time:** about 4–5 hours, in two waves of 12 tasks of about 2 hours. The task limit is 8 hours.
- **Machine:** spot `e2-standard-2`, 7 GB requested, peak 2.7 GB in the pilot. 50 GB `pd-standard` disk.
- **Compute:** about $1.50–2.00 at $0.03–0.04 an hour. Disk about $0.15. A preempted task resumes from its last finished block.
- **Stored:** a sparse Google block is a few MB, and a dense TEMPO block like `E000N40` is 158 MB. The Google seed is 5.0 GB over 145 blocks, and perhaps 60–100 TEMPO blocks are dense, so about 10–25 GB, $0.25–0.60 a month at $0.023 per GB.
- **Transfer:** the seeds and the sprout are all in `nature-watch-bucket` (EU), read from `europe-west1` at $0.02 a GiB, and writes are charged $0.02 a GiB for replication (see the billing check in [`tiles/README.md`](../tiles/README.md#billing-check)). About 1,000 write operations, under $0.01.
- About $2.50 at most in all, with storage of $0.25–0.60 a month after it. The pilot objects in the scratch prefix are deleted once the full run is checked.

### Full run

Approved by the user on 18 November 2026 with the expected cost above. Submitted at 14:07 UTC: 24 tasks, 488 blocks, 12 at a time, spot `e2-standard-2`, 50 GB `pd-standard` disk, up to 3 retries a task.

- job: `sprout-buildings-2023-v1-202611181407`, `europe-west1`
- output: `gs://nature-watch-bucket/sprouts/buildings/2023/v1/blocks/`, `<block>.tif` and `<block>.json`
- status: `gcloud batch jobs describe sprout-buildings-2023-v1-202611181407 --location=europe-west1 --project=nature-watch-387210`
- tasks: `gcloud batch tasks list --job=sprout-buildings-2023-v1-202611181407 --location=europe-west1 --project=nature-watch-387210`
- cancel: `gcloud batch jobs delete sprout-buildings-2023-v1-202611181407 --location=europe-west1 --project=nature-watch-387210`
- totals so far: `python sprout/buildings.py records`
- after it finishes: `python sprout/buildings.py collect`, then `python sprout/buildings.py check`
- result: succeeded, run duration 21,583 s (6.0 hours, 14:09 to 20:09 UTC on 18 November 2026), 24 of 24 tasks. At 18:11 UTC Batch reported `CODE_GCE_QUOTA_EXCEEDED` once while starting a machine and went on. With that and uneven tasks, the run took longer than the 4–5 hour estimate. Batch deleted every machine; `gcloud compute instances list` is empty.
- `collect` wrote `buildings-2023.vrt`, `collection.json` and `buildings-2023-v1.json` on 19 November 2026 at 07:25 UTC. The pilot objects and the code in `gs://nature-watch-bucket/scratch/sprout/buildings-2023-v1/`, 163,388,252 bytes, were deleted afterwards.

### Global result

| | |
| --- | --- |
| Blocks | 488 records; 363 COGs; 125 blocks with no cell from either source wrote only the record |
| Bytes stored | 8,299,032,932 in the prefix: 8,298,520,056 of COGs, the VRT (207,111), the STAC files (86,113) and the records |
| Largest block | `E110N30` (eastern China), 358,558,000 bytes |
| Google cells | 101,749,685,092, of which 1,398,072,834 are above 0. Both equal the Google seed's `summary.json` |
| TEMPO cells | 155,110,124,828, of which 4,060,572,082 are above 0. The seed rule set 192,734,912 cells to 0 |
| Block time | 145,566 s summed (40.4 hours), 124–558 s a block, slowest `E170N50` |
| Peak memory | 2,914,246,656 bytes in any block, of 7 GB requested |
| Cost | about 41.5 machine-hours of spot `e2-standard-2` at $0.03–0.04, about $1.25–1.65, plus about $0.11 of `pd-standard` disk. Inside the approved $2.50. Storage about $0.19 a month at $0.023 per GB. Transfer was not counted |

### Check against task 01

Read through the published VRT on 19 November 2026 with `python sprout/buildings.py check`. Task 01's figure for a Google box is `ee_box.py --value mean`; for a TEMPO box it is `compare.py tempo_kept` with seed 0.15 within 2 km.

| Box | Source cells (none, Google, TEMPO) | Sprout km² | Task 01 km² |
| --- | --- | ---: | ---: |
| kongoussi | 0, 33,852, 0 | 1.3035 | 1.3042 |
| mopti | 0, 33,852, 0 | 0.8577 | 0.8578 |
| timia | 0, 34,580, 0 | 0.0793 | 0.0793 |
| bardai | 0, 35,308, 0 | 0.1306 | 0.1308 |
| mueda | 0, 33,488, 0 | 0.9519 | 0.9525 |
| bria | 0, 33,124, 0 | 0.7953 | 0.7959 |
| in-salah-south | 0, 50,576, 0 | 0.0001 | not cached |
| saint-flour | 0, 0, 45,720 | 0.6780 | 0.6779 |
| kansas | 0, 0, 60,168 | 0.0918 | 0.0917 |
| ti-tree | 0, 0, 51,012 | 0.0232 | 0.0239 |
| korgalzhyn | 5,631, 0, 67,809 | 0.3562 | 0.3563 |
| lairg | 11,153, 0, 76,975 | 0.0712 | 0.0708 |

- The Google boxes are 0.00–0.08% below task 01. The seed stores presence as `value / 250`, so each cell is rounded to the nearest 0.004.
- in-salah-south is all Google, so TEMPO's false positives there are not shown.
- The cells with no source in Korgalzhyn and Lairg are exactly the cells where task 01 found no TEMPO tile.
- Ti Tree is 0.0007 km² lower. All of it is in 16 cells of column 108, beside the zoom 11 TEMPO tile seam at column 109: the sprout averages both tiles there and task 01 took one (see the Kansas seam above). The 75 cells that round to 0 hold under 0.0001 km².
- Lairg is 0.0004 km² higher. Task 01 saw no seed outside its box, and the sprout does, so it keeps 77 more cells (0.0005 km²).

## buildings 2023 v2

`sprout/buildings_v2.py` writes sprout `buildings-2023-v2` from sprout v1 with Google's speckle rule applied once, so the stats, the tiles and pressure read one cleaned layer ([`cookbook/recipes/buildings-2023-v2.yaml`](../cookbook/recipes/buildings-2023-v2.yaml); the rule and why are in [`buildings/README.md`](../buildings/README.md), "Google speckle, resumed"). Stats Ledger parcel, task 01.

```bash
python sprout/buildings_v2.py window kongoussi-window bria-window kocho-window edge-window   # laptop check, part 1
python buildings/batch.py v2check                                                           # laptop check, part 2
python sprout/buildings_v2.py plan                                  # 488 blocks (363 with a v1 COG) in 48 tasks
python sprout/buildings_v2.py submit --pilot W010N10,E020N00,E000N20 [--approved]
python sprout/buildings_v2.py records [--pilot]
python sprout/buildings_v2.py submit [--approved]                   # every block
python sprout/buildings_v2.py collect                               # the VRT and STAC files, after every block has a record
python sprout/buildings_v2.py check [--pilot]                       # the comparison boxes
python -m pytest sprout; python -m pytest buildings; python -m pytest cookbook
```

**Per block.** One v2 block for each v1 block, with v1's name, grid, bands and COG options. The block is read from the v1 VRT in strips of 1,024 rows, each with 72 more cells on every side, so a seed in the next block or strip counts, and `speckle_rule` (`buildings/speckle.py`, which the tiles import too) is applied: on Google cells only, a cell below 0.012 is 0, and a cell is 0 unless a Google cell within 72 cells, in a square, reaches 0.15 in v1. A cell set to 0 keeps source 1. TEMPO cells and the source band are as in v1. A block without a v1 COG writes only its record. The record adds Google's built cells and share sum before and after, and the cells the floor and the seed each set to 0.

### Laptop check, 18 December 2026

**Against the tiles' cleaned cuts.** The four task 04 windows of `buildings/boxes.yaml` were cleaned from the v1 VRT with `clean_rows`, over the whole extent of each window cut. Each cut equals the VRT, cell for cell. The cleaned cut that the tiles' window flow wrote (`cleaned_path`) applies the rule to the cut alone, so its seeds stop at the cut's edge; inside 72 cells of that edge, every cell sees every seed in both.

| Window | Cells inside the edge | Differ from the cut cleaned by the tiles | Differ in the outer 72 cells | Google built cells, v1 → v2 | Floor / seed set to 0 | Google share sum, v1 → v2 | Read |
| --- | ---: | ---: | ---: | --- | --- | --- | ---: |
| Kongoussi | 23,620,038 | 0 | 75 | 615,987 → 436,483 | 178,254 / 1,250 | 50,325 → 49,372 (98.1%) | 1,975,399 B |
| Bria | 20,667,362 | 0 | 47 | 46,493 → 20,788 | 23,246 / 2,459 | 2,177 → 1,993 (91.5%) | 199,497 B |
| Kocho | 20,683,546 | 0 | 0 | 20,674 → 328 | 18,497 / 1,849 | 150 → 29 (19.3%) | 129,515 B |
| Edge | 24,605,438 | 0 | 2 | 20,393 → 11,637 | 7,979 / 777 | 2,162 → 2,102 (97.2%) | 202,162 B |

The outer cells that differ see a seed beyond the cut, which the tiles' per-tile read also sees. No TEMPO cell and no source value changed. The Edge window has 12,474,628 TEMPO cells.

**Against the published tiles.** `buildings/batch.py v2check` renders every zoom 12 tile under each window's zoom 11 tiles from the v2 cut with the rule off, encodes it with the archive's settings, and reads the same tile from `gs://nature-watch-tiles/buildings/2023/v1/buildings.pmtiles` with range requests. All 756 tiles are the same bytes, the 317 the archive stores and the 439 it drops as empty: Kongoussi 196 (195 stored), Bria 168 (78), Kocho 168 (7), Edge 224 (37). The reads were 1,420,721 bytes in 329 range requests, all four windows together. So tiles built from v2 with the rule off would be the archive.

A 1,500 × 1,200 cell block at Kongoussi, built on the laptop with `build_block` through the VRT, equals the window's v2 cut.

### Pilot

Three blocks, approved with the task file for under $0.05: `W010N10` (Kongoussi, 37,441,110 bytes in v1), `E020N00` (Bria and Kocho, 18,338,733) and `E000N20` (Google's edge beside TEMPO, 5,654,694). Submitted 18 December 2026 at 14:50 UTC. One spot `n2-standard-2`, 30 GB `pd-standard`.

- job: `sprout-buildings-2023-v2-pilot-202612181450`, `europe-west1`
- output: `gs://nature-watch-bucket/scratch/sprout/buildings-2023-v2/pilot/`, `<block>.tif` and `<block>.json`
- status: `gcloud batch jobs describe sprout-buildings-2023-v2-pilot-202612181450 --location=europe-west1 --project=nature-watch-387210`
- cancel: `gcloud batch jobs delete sprout-buildings-2023-v2-pilot-202612181450 --location=europe-west1 --project=nature-watch-387210`
- records: `python sprout/buildings_v2.py records --pilot`
- result: succeeded, run duration 380 s (14:51:47 to 14:58:07 UTC), first attempt. Batch deleted the machine when the task ended.

| Block | v1 bytes | v2 bytes | Google built cells, v1 → v2 | Floor / seed set to 0 | Google share sum, v1 → v2 | TEMPO cells changed | Seconds | Peak memory |
| --- | ---: | ---: | --- | --- | --- | ---: | ---: | ---: |
| `W010N10` | 37,441,110 | 26,684,882 | 16,628,751 → 10,764,075 | 5,657,121 / 207,555 | 1,423,862 → 1,388,580 (97.5%) | 0 | 126.8 | 1,919,635,456 |
| `E020N00` | 18,338,733 | 12,052,103 | 6,609,879 → 3,656,089 | 2,725,579 / 228,211 | 360,707 → 339,620 (94.2%) | 0 | 124.7 | 2,174,771,200 |
| `E000N20` | 5,654,694 | 4,351,510 | 772,834 → 315,058 | 399,416 / 58,360 | 57,478 → 54,112 (94.1%) | 0 | 123.2 | 2,336,321,536 |

The Google and TEMPO cell counts, and `E000N20`'s 9,245 TEMPO built cells, are v1's. `python sprout/buildings_v2.py pilotcheck`, read through HTTPS on 18 December 2026:

- Every window inside a pilot block equals its v2 cut from the laptop check: Kongoussi 25,040,598 cells, Bria 22,000,946, Kocho 22,018,282, and the 18,044,656 cells of the Edge window west of 10° E, which is the block's east edge. None differ.
- The outer 72 cells on every side of each block, 11,520,000 a block, equal `clean_rows` over the v1 VRT, whose seeds come from the neighbouring blocks, in share and source. None differ.

### Expected cost of the full run, written 18 December 2026 before it

- **Work:** 488 blocks in 48 tasks of 6–12 blocks; 363 have a v1 COG, all 40,000 × 40,000 cells, and 125 write only a record. The pilot blocks took 123–127 s each whatever their density (5.7–37 MB in v1), so the time is the whole grid read and the dilation, not the bytes. Take 120–180 s a block for the denser blocks up to 359 MB: 12–18 task-hours.
- **Machine and wall time:** spot `n2-standard-2`, 16 at a time (32 CPUs across all regions, 0 in use), 30 GB `pd-standard`. Peak memory 2.3 GB of 7 GB requested. Three waves of tasks of 15–25 minutes: about 1–1.5 hours.
- **Compute:** about 14–20 machine-hours with start-up, $0.30–0.80 at spot N2 rates. Disk about $0.03.
- **Transfer:** v1 is read once from `nature-watch-bucket` (`EU`) in `europe-west1`, 8.3 GB with the strip margins, about $0.16 at $0.02 a GiB. v2 is about 0.70 of v1 in the pilot, about 5.8 GB written, about $0.11 of replication at $0.02 a GiB. About 1,500 write operations, under $0.01.
- **Stored:** about 5.8 GB, about $0.13–0.15 a month. v1 stays until the ledger's tally COGs read v2 (the parcel's Deferred list).
- About $0.60–1.10 in all. The pilot blocks are not reused: the full run writes to `sprouts/buildings/2023/v2/blocks/`, and the pilot objects in scratch are deleted once it is checked.

### Full run

Approved by the user on 18 December 2026 with the expected cost above. Submitted at 17:11 UTC: 48 tasks, 488 blocks, 16 at a time, spot `n2-standard-2`, 30 GB `pd-standard` disk, up to 3 retries a task. The output prefix was empty.

- job: `sprout-buildings-2023-v2-202612181711`, `europe-west1`
- output: `gs://nature-watch-bucket/sprouts/buildings/2023/v2/blocks/`, `<block>.tif` and `<block>.json`
- status: `gcloud batch jobs describe sprout-buildings-2023-v2-202612181711 --location=europe-west1 --project=nature-watch-387210`
- tasks: `gcloud batch tasks list --job=sprout-buildings-2023-v2-202612181711 --location=europe-west1 --project=nature-watch-387210`
- cancel: `gcloud batch jobs delete sprout-buildings-2023-v2-202612181711 --location=europe-west1 --project=nature-watch-387210`
- totals so far: `python sprout/buildings_v2.py records`
- after it finishes: `python sprout/buildings_v2.py collect`, then `python sprout/buildings_v2.py check`
- result: succeeded, run duration 3,582 s (17:12 to 18:12 UTC), 48 of 48 tasks, each on its first attempt. Only 8 machines ran at a time, not 16: the region allows 8 external addresses (`IN_USE_ADDRESSES`), one a machine, and Batch logged `CODE_GCE_QUOTA_EXCEEDED` while it waited for one. The CPU quotas were not the limit. Batch deleted every machine; `gcloud compute instances list` is empty.
- `collect` wrote `buildings-2023.vrt`, `collection.json` and `buildings-2023-v2.json` on 18 December 2026 at 20:40 UTC. The pilot objects and the code in `gs://nature-watch-bucket/scratch/sprout/buildings-2023-v2/`, 43,279,293 bytes, were deleted afterwards.

Version 1 was deleted on 20 December 2026 (Stats Ledger task 04), after the tallies read version 2: 8,299,032,932 bytes.

### Global result

| | |
| --- | --- |
| Blocks | 488 records; 363 COGs; 125 blocks with no v1 COG wrote only the record |
| Bytes stored | 7,710,933,791 in the prefix: 7,710,407,499 of COGs (v1: 8,298,520,056), the VRT, the STAC files and the records |
| Largest block | `E110N30` (eastern China), 358,558,152 bytes, nearly all TEMPO |
| Google cells | 101,749,685,092, as v1. Above 0: 1,398,072,834 in v1, 1,003,743,396 in v2. The floor set 374,150,464 to 0 and the seed 20,178,974 |
| Google share sum | 191,791,662 in v1, 189,327,946 in v2 (98.7%), in cells × share |
| TEMPO cells | 155,110,124,828, of which 4,060,572,082 are above 0, both as v1. No TEMPO cell changed |
| Block time | 25,835 s summed (7.2 hours), at most 144 s a block (`E080N20`). A block with no Google cell skips the rule, so the 363 blocks took 71 s on average, against 125 s in the Google-heavy pilot |
| Peak memory | 3,033,120,768 bytes in any block, of 7 GB requested |
| Cost | 7.22 task-hours of spot `n2-standard-2` plus start-up, about 8–9 machine-hours, about $0.20–0.30, plus about $0.02 of `pd-standard` disk. Reading v1 and writing v2 in the `EU` bucket about $0.30. About $0.50–0.60 in all, under the approved $0.60–1.10. Storage about $0.18 a month at $0.023 per GB, beside v1's $0.19 until v1 is deleted |

### Check against task 01 and v1

Read through the published v2 VRT on 18 December 2026 with `python sprout/buildings_v2.py check`. The v1 column is the check above.

| Box | Source cells (none, Google, TEMPO) | v2 km² | v1 km² | Task 01 km² |
| --- | --- | ---: | ---: | ---: |
| kongoussi | 0, 33,852, 0 | 1.2975 | 1.3035 | 1.3042 |
| mopti | 0, 33,852, 0 | 0.8559 | 0.8577 | 0.8578 |
| timia | 0, 34,580, 0 | 0.0785 | 0.0793 | 0.0793 |
| bardai | 0, 35,308, 0 | 0.1284 | 0.1306 | 0.1308 |
| mueda | 0, 33,488, 0 | 0.9440 | 0.9519 | 0.9525 |
| bria | 0, 33,124, 0 | 0.7881 | 0.7953 | 0.7959 |
| in-salah-south | 0, 50,576, 0 | 0.0000 | 0.0001 | not cached |
| saint-flour | 0, 0, 45,720 | 0.6780 | 0.6780 | 0.6779 |
| kansas | 0, 0, 60,168 | 0.0918 | 0.0918 | 0.0917 |
| ti-tree | 0, 0, 51,012 | 0.0232 | 0.0232 | 0.0239 |
| korgalzhyn | 5,631, 0, 67,809 | 0.3562 | 0.3562 | 0.3563 |
| lairg | 11,153, 0, 76,975 | 0.0712 | 0.0712 | 0.0708 |

- The TEMPO boxes are v1's to the fourth decimal.
- The Google settlement boxes lose 0.2–1.7% of v1's built area, the faint cells below the floor at their edges. Task 03b found that a floor of 0.012 keeps 97–99% of real built area in these boxes.
- in-salah-south, empty desert, goes from 0.0001 km² to 0.

## pressure 2015-2025 v1

Stats Ledger task 07. The recipe is [`cookbook/recipes/pressure-2015-2025-v1.yaml`](../cookbook/recipes/pressure-2015-2025-v1.yaml) and the code `pressure.py`. Each pixel gets one class a year, 2015–2025: the first pressure present in the order built, mines, oil and gas sites, power sites, dams and reservoirs, roads, railways, power lines, pipelines, water works, cropland, tree loss since 2001. A pixel with none is water or Old-growth by Hansen's `datamask`, or nodata (255) where the datamask has no data. A pressure keeps its class on water or nodata, such as a platform offshore.

- **Years.** A snapshot counts in every year. Mines, oil and gas sites, dams and pipelines count from their sprout's `since` year, and every year when undated. Cropland 2025 is the 2024 sprout. Tree loss in year Y is `lossyear` 1 to Y − 2000 where `treecover2000` is at least 10%. The recipe's `data_year` says where a year is carried.
- **Built** is a building share of at least 0.2 (raw value 50 of 250).
- **Corrections.** Cropland applies its year's `remove` corrections, as the tallies do. Mines applies each approved correction in the years it names: the mine added for 2026 does not count before 2026.
- **Dams v4.** `dams/sprout.py` keeps v3's `kind` and adds `since` ([`dams-2026-10-v4.yaml`](../cookbook/recipes/dams-2026-10-v4.yaml)). It burns the record shapes of the block and its neighbours, each with its dam's year from `index.parquet`, with v3's rule. A cell keeps the earliest dated year. Records blocks are named by their south-west corner (`30S_030E` is 30–20° S). 3,125 dams are dated before 1901 and stored as 1.
- **Objects.** One 11-band uint8 COG per 10° block (band 1 is 2015), and in the same pass one ledger column a year, `pressure-<year>-v1`, with one float32 band a class at 0.01°, as `stats/tallies.py` writes them. `ledger.pressure_column(year)` reads the sprout's band for the year, so `run.py` can count it.

### Sample, 22 December 2026

On the laptop, over the three windows of the ledger sample (59,880 km²). The inputs are the task 03 copies, plus the `since` bands of mines, oil and gas sites and pipelines, dams v4 built from the records, and the datamask read from the publisher's bucket (27 MB read).

```bash
.venv/bin/python -m pytest sprout/test_pressure.py
python dams/sprout.py window kruger-south selous-nyerere niger-delta
python sprout/pressure.py window kruger-south selous-nyerere niger-delta
python sprout/pressure.py check kruger-south selous-nyerere niger-delta
```

| Check | Result |
| --- | --- |
| Dams v4 `kind` against v3 | equal in all three windows; no dated shape burns outside v3's cells |
| Classes against a pixel-by-pixel reference of the order | 726,000 pixel-years at random, 0 differ |
| Classes sum to the datamask's valid area, every year | yes, in every window; pressure on datamask nodata 0 km² |
| A class larger than its layer that year | none |
| A dated pixel counted before its year | none |
| Overlaps in 2024 (roads + cropland, built + roads, cropland + tree loss and four more) | every pixel takes the earlier class |
| Tallies against the sprout read back through `ledger.pressure_column` | equal |
| Each of the 48 window places, every year and class, ledger against a direct full-resolution count | 0 failures, worst 1.6e-5 km² |

What the windows show, in km²:

| Window | Year | Old-growth | Built | Roads | Dams | Cropland | Tree loss | Water |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `kruger-south` | 2015 | 9,250.1 | 121.1 | 629.0 | 49.2 | 557.0 | 456.0 | 10.3 |
| `kruger-south` | 2025 | 9,028.1 | 121.1 | 629.0 | 49.2 | 531.0 | 704.0 | 10.2 |
| `selous-nyerere` | 2015 | 35,278.6 | 5.1 | 103.4 | 2.7 | 96.0 | 911.2 | 80.2 |
| `selous-nyerere` | 2025 | 33,797.8 | 5.1 | 103.4 | 781.9 | 311.7 | 1,428.5 | 48.8 |
| `niger-delta` | 2015 | 10,646.5 | 242.3 | 354.3 | 0 | 7.6 | 355.7 | 552.7 |
| `niger-delta` | 2025 | 9,804.0 | 242.3 | 354.3 | 0 | 14.7 | 1,191.0 | 552.4 |

The Julius Nyerere reservoir turns 779 km² into dams in 2022, its year in the records, 31 km² of it river water before. The niger-delta pipelines and sites with years switch on from 2015 to 2025.

- **Time.** The build alone took 6.9 s for `selous-nyerere` (read 0.8 s, classes and tallies 4.3 s, write 1.0 s, COG 0.6 s), about 1.9 × 10⁻⁴ s a km². Most pixels hold no layer that changes by year and are classed once. The tally counts pixels per row, cell and class, then weights by the row's area.
- **Memory.** 1.5 GB at most, with the checks, for 640-row strips 1° wide.
- **Sizes.** The sprout is about 166 bytes a km² of these windows (9.9 MB for 59,880 km²), and the 11 tally columns about 168 (10.1 MB). The inputs were 47.6 MB.
- **Rows.** Of the 7,392 class figures of the 48 window places (14 classes, 11 years), 3,356 (45%) are not 0, about 6.4 a place and year: from 2 for a small reserve to 14 for the Niger Delta swamp forests.

### Expected cost, written 22 December 2026 before any run

Rates as in the [ledger estimate](../stats/README.md#expected-global-cost): spot `n2-standard-2` at $0.049 a machine-hour with disk and address, a Batch vCPU half as fast as the laptop, and $0.02 a GiB to read or write `nature-watch-bucket` from `europe-west1`. Task 05 showed that reads decide the bill, so each full run is priced again from its pilot's measured bytes read.

| Step | Estimate |
| --- | --- |
| Datamask copy | 504 tiles, 8,382,109,151 bytes (7.81 GiB), server-side as in task 02; the publisher pays the transfer (requester-pays off). About $0.16 of replication, $0.20 a month |
| Dams v4 | Reads v3 (575 MB) and the record shapes once; under one machine-hour. Under $0.05, and about $0.02 a month |
| Build and tallies | 536 blocks (504 with a datamask tile, 32 more that another input reaches), 482 million km², about 150 million of it land. Reads every input once, about 119 GB (111 GiB): Hansen 75.9 GB with the datamask, cropland 25 GB, Buildings 7.7 GB, the other sprouts 10.8 GB, $2.2. Compute about 10 laptop-hours, 20–25 machine-hours, $1.0–1.2. Writes 15–25 GB of sprout and 15–35 GB of tallies, $0.6–1.2. **About $3.8–4.6**, plus the five-block pilot, about $0.15 |
| Storage | Sprout and tallies 30–60 GB, about $0.7–1.4 a month |
| Count | `run.py` on the 50,989 boundaries for the 11 columns, the covers worked out again and not written. Task 05's columns other than Hansen took 58–95 s each over the pilot, so 11 columns are about 45% of its count: 10–12 machine-hours, $0.5–0.6. Reads of the sprout under the rims and the tallies under the interiors, about 10–40 GiB, $0.2–0.8. **About $0.7–1.4**, plus the 941-place pilot, about $0.1 |
| Load | Under one machine-hour, under $0.05 |
| Database | 7.85 million class figures, of which about 45–65% are not 0: 3.5–5.1 million `place_stats` rows at task 05's 480 bytes a row with indexes, 1.7–2.5 GB. The database goes from 6.3 GB to 8.0–8.8 GB of its 16 GB |

**In all about $4.8–6.4 once, and $0.9–1.6 a month of storage.**

### Runs

Approved by the user on 22 December 2026: the datamask copy (`seed/README.md`), dams v4 and the five-block pilot. The full build and the count wait for the pilot's measured bytes and time.

**Dams v4.** `sprout-dams-2026-10-v4-202612221415`, code f0de8dc, 8 tasks on spot `n2-standard-2`, every v3 block (289), submitted 22 December 2026 at 14:15 UTC.

```bash
python dams/sprout.py submit --approved
python dams/sprout.py records
python dams/sprout.py collect
```

It ran 2,354 s and succeeded. 289 blocks, 1,072,747,436 bytes in `gs://nature-watch-bucket/sprouts/dams/2026-10/v4/` with `dams-2026-10.vrt`. 138,749 dated shapes; 540,526,976 of the 669,757,773 dam and reservoir cells are dated (81%), 9,960,235 of them after 2015. No dated shape burned outside v3's cells. Through the VRTs, `kind` equals v3 and the whole of v4 equals the laptop windows. 16,383 block-seconds (57 s a block, at most 71 s), peak memory 6.5 GB: each block burns its shapes onto two whole-block grids. About 5.2 machine-hours with start-up, about $0.25, over the "under $0.05" estimated: the estimate left out reading and writing 40,000 × 40,000 cells a block.

**Pilot.** `sprout-pressure-2015-2025-v1-pilot-202612221457`, code 265f184, one task on spot `n2-standard-2`, the five blocks of the tally pilot (E030S30, E030S20, E030S10, E000N00, E020N00), into `gs://nature-watch-bucket/scratch/sprout/pressure-2015-2025-v1/pilot/` and `scratch/tallies/pilot/pressure-<year>-v1/`. It ran 2,902 s and succeeded.

| | |
| --- | --- |
| Check (`pilotcheck`) | the three windows cut from the pilot COGs equal the laptop sprouts in all 880,000,000 pixel-years, and every tally cell agrees |
| Time | 2,856 block-seconds, 571 a block, at most 659: read 597, classes and tallies 1,388, write 270, COG 496 |
| Read | 5,068,053,979 bytes from the bucket, about 1 GB a block |
| Written | sprout 933,537,166 bytes, tallies 622,277,989 |
| Peak memory | 6,853,734,400 bytes of the 7,000 MiB task |
| Ground | 4.71 million km² counted: Old-growth 3.59 million, cropland 489,000, water 356,000, tree loss 165,000, roads 80,000, built 16,600, dams 9,500 |
| Cost | about 0.8 machine-hours, 5.1 GB read and 1.6 GB written: about $0.15 |

**Scaled to the full build.** The pilot's blocks are dense: they hold 4.71 of the roughly 160 million km² that the datamask counts, so the full build is about 34 times the pilot, plus the ocean blocks.

- Time: about 27 task-hours over the ground, and up to 15 more for the ocean and sparse blocks that only read and write nodata. That is 30–45 machine-hours with start-up, about $1.5–2.2.
- Read: 34 times the pilot is more than every input once (119 GB), so the read is bounded by that, 100–111 GiB, about $2.0–2.2. Each block reads its inputs once.
- Written: about 53 GB, $1.0; storage about $1.2 a month.
- Memory: the pilot came within 0.5 GB of the task's limit. The full run halves the strip (8 cells, 320 rows), which keeps the machine at `n2-standard-2`.
- **About $4.5–5.4**, against the $5 the full build was gated on.

**Full build, in waves.** The job as first written could retry a task 3 times for up to 8 hours each, so nothing bounded a runaway. Code 54e62eb halves the strip to 8 cells, limits a task to 3 hours and 1 retry, and adds `submit --tasks N`, which submits the plan's first N of 48 tasks; a later submit skips the blocks already written. The densest task, 12 blocks like the pilot's, needs about 2 hours.

- Wave 1: `sprout-pressure-2015-2025-v1-202612221749`, submitted 22 December 2026 17:51 UTC, 8 tasks, 89 blocks (E000N00 to E050S60), 8 at a time. At most 8 × 2 × 3 = 48 machine-hours, about $2.4, plus its reads: about $3 in the worst case.
  - Status: `gcloud batch jobs describe sprout-pressure-2015-2025-v1-202612221749 --location=europe-west1 --project=nature-watch-387210`
  - Cancel: `gcloud batch jobs delete sprout-pressure-2015-2025-v1-202612221749 --location=europe-west1 --project=nature-watch-387210`
  - Output: `gs://nature-watch-bucket/sprouts/pressure/2015-2025/v1/blocks/` and `tallies/pressure-<year>-v1/0.01/v1/`. `python sprout/pressure.py records` sums its records.
  - Before wave 2: compare its cost per block, peak memory and longest task with the scaling above.
  - Result, 22 December 2026: the job ran 5,777 s and ended FAILED: tasks 0 and 2–7 succeeded, and task 1 was preempted again after its one retry. 84 of the 89 blocks are written; E010N10 to E010N50 are not, and the next submit builds them. 30,345 block-seconds (at most 668), 32.4 GB read, sprout 6.11 GB and tallies 5.16 GB written, peak memory 5.69 GB of 7,000 MiB, 41.5 million km² counted. About 9–10 machine-hours, about $1.3.
- Wave 2: `sprout-pressure-2015-2025-v1-202612222113`, submitted 22 December 2026 21:13 UTC, code df2c966, the whole plan of 48 tasks, 8 at a time. Tasks whose blocks are written skip them; 452 blocks remain, expected about $3.5, at most about $14.
  - Status: `gcloud batch jobs describe sprout-pressure-2015-2025-v1-202612222113 --location=europe-west1 --project=nature-watch-387210`
  - Cancel: `gcloud batch jobs delete sprout-pressure-2015-2025-v1-202612222113 --location=europe-west1 --project=nature-watch-387210`
  - If a task fails again, submit the plan once more; only its unwritten blocks run.
  - Result, 23 December 2026: SUCCEEDED in 16,859 s, all 48 tasks; with wave 1 every one of the 536 blocks is written, 382 of them holding data. Over both waves: 153,654 block-seconds (at most 777), 43.5 hours of tasks running, 132.9 GB read, sprout 23.8 GB and tallies 19.7 GB written, peak memory 5.69 GB. About 48 machine-hours with start-up ($2.35), reads $2.48 and writes $0.81: **about $5.6**, just over the $4.5–5.4 estimate. The read ran 12% above every input read once: the 320-row strips read some COG tile rows twice. Storage about $0.9 a month.

**Collect, 23 December 2026.** `python sprout/pressure.py collect` wrote `pressure-2015-2025.vrt` (11 bands, one a year, nodata 255 where no block has a COG), `collection.json` and `pressure-2015-2025-v1.json` beside the blocks, and each year's `pressure-<year>-v1.vrt` and `tally.json` beside its tally blocks: 382 of 536 blocks with data. The tally totals hold 155.26 million km² in every year; tree loss grows from 2.73 million km² in 2015 to 5.52 million in 2025, and Old-growth falls from 111.0 to 107.5 million. `python sprout/pressure.py fullcheck` read the three windows through the published VRTs: the sprout equals the laptop windows in all 880,000,000 pixel-years, and every tally cell agrees. Cost: a few cents.

The pilot blocks and tallies and the job code under `scratch/sprout/pressure-2015-2025-v1/` and `scratch/tallies/pilot/`, 1,557,012,835 bytes, were deleted on 23 December 2026.
