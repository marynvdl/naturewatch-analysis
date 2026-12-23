# Seed

How the pipelines fit together is [`docs/pipelines.md`](../docs/pipelines.md). This page is the cropland 2024 run.

Downloads the GLAD annual cropland tiles named in a cookbook recipe, checks them, and writes a mainland South Africa clip under the recipe's seed path. That is the version 1 command. The global recipe uses `transfer` and `check`. Those commands do not download the tiles to the laptop and do not write a clip.

The recipe is the catalog. This script reads it and does not edit it. Open one tile with `sample` and record its source codes in the recipe before `run` downloads the rest.

## Checks

Each tile must match the recipe:

- geographic CRS, WGS84 (`EPSG:4326`)
- pixel size `0.00025°`
- the cropland value `100` appears in the set of tiles
- no pixel value other than the codes recorded in the recipe
- the source file's nodata flag matches the recipe (unset for this year)

The clip keeps those source codes inside the boundary. Pixels outside mainland South Africa are the clip nodata value, `255`. Parts of the boundary that miss the tiles, including the Prince Edward Islands, are left out. One pixel at 28°E, 26.2°S must match the source tile, so the clip stays on the same grid.

## Run

```bash
pip install -r cookbook/requirements.txt
python seed/cropland.py sample
python seed/cropland.py run
python -m pytest seed cookbook
```

`run` fetches every tile in the recipe, writes the clip, and uploads both to `seed.path`. GDAL's Python bindings come with the GDAL install. No virtual machine is started, and there is no GitHub workflow for this step.

Tiles are saved under `data/seed/cropland-2024/`, which git ignores. A download resumes in 2 MB ranges because the GLAD server closes long connections.

## cropland 2024

`20S_020E.tif` was opened on 22 October 2026 before the other tiles. Every pixel is `0` or `100`. The file sets no nodata value. `0` is everything that is not cropland, and `100` is cropland. The recipe records that. The clip is `gs://nature-watch-bucket/seeds/cropland/glad/2024/v1/cropland-glad-2024-zaf.tif`.

The boundary is geoBoundaries ZAF ADM0 for 2020 (OCHA ROSEA and the South African Municipal Demarcation Board), pinned to geoBoundaries commit `9469f09`.

## Cost for this step

Run on 22 October 2026 from a laptop. No virtual machine was started.

The six tiles and the clip are in `gs://nature-watch-bucket/seeds/cropland/glad/2024/v1/`. New objects are 150,779,903 bytes. The prefix total is 150,779,952 bytes, which includes the 49-byte `.keep` marker from the cookbook step. The clip is 38,478,988 bytes. The sprout prefix was not written.

Downloading the tiles took 568 seconds, including two attempts that the GLAD server reset before the ranged download. `python seed/cropland.py run` then took 847 seconds to check the six files, clip them, and upload. Peak memory of that process was 1,253,572,608 bytes.

All six tiles are `EPSG:4326`, `0.00025°`, uint8, with no nodata flag. Every pixel is `0` or `100`, and `100` appears in each tile. The clip origin is `(16.45175, -22.125)`. Inside the boundary it has 1,680,109,285 pixels of `0` and 130,854,661 pixels of `100`. The boundary kept for the clip has 11 parts that meet the tiles, including the small islands along the Cape coast, and one interior ring. The Prince Edward Islands fall outside the tiles and are not in the clip.

## cropland 2024 global

Run on 30 October 2026. The transfer and the check are finished.

`transfer` read `cookbook/recipes/cropland-2024-v2.yaml`, wrote a URL list, and submitted one Storage Transfer Service job into `gs://nature-watch-bucket/seeds/cropland/glad/2024/v2/`. The job is not on a schedule. Storage Transfer writes each object as the source host plus the URL path. Later checks read that object and leave it there. There is no country clip and no clip file.

The 2024 check `seed-cropland-glad-2024-v2` was submitted with a move. A tile that passed is kept at `gs://nature-watch-bucket/seeds/cropland/glad/2024/v2/20S_020E.tif`. The object it read first, `gs://nature-watch-bucket/seeds/cropland/glad/2024/v2/glad.umd.edu/datasets/annual-croplands/2024/20S_020E.tif`, is gone. The version 1 prefix is not a destination.

The check is one spot `e2-standard-2` in `europe-west1` with a 30 GB disk and a 12 hour limit. It reads one tile at a time from the bucket and deletes the local copy. Batch deletes the virtual machine when the task ends. The URL list stays at `gs://nature-watch-bucket/scratch/seed/cropland-2024-v2/urls.tsv`. The 2024 job also rewrote each tile that passed onto the flat file name and deleted the host path. A later check does not.

The transfer command grants `roles/storage.legacyBucketWriter` and `roles/storage.objectViewer` on `nature-watch-bucket` to `project-637146989512@storage-transfer-service.iam.gserviceaccount.com`. The writer role does not include object reads. The private URL list and the never-overwrite check need `storage.objects.get`.

```bash
python seed/cropland.py transfer --recipe cookbook/recipes/cropland-2024-v2.yaml
python seed/cropland.py check --recipe cookbook/recipes/cropland-2024-v2.yaml
```

| | |
| --- | --- |
| Transfer job | `transferJobs/cropland-2024-v2-seed` |
| Transfer operation | `transferOperations/transferJobs-cropland-2024-v2-seed-13675014377511653293` |
| Transfer status | `gcloud transfer operations describe transferOperations/transferJobs-cropland-2024-v2-seed-13675014377511653293 --project=nature-watch-387210` |
| Cancel a running transfer | `gcloud transfer operations cancel OPERATION --project=nature-watch-387210` |
| Check job | `seed-cropland-glad-2024-v2` |
| Check status | `gcloud batch jobs describe seed-cropland-glad-2024-v2 --location=europe-west1 --project=nature-watch-387210` |
| Cancel the check | `gcloud batch jobs delete seed-cropland-glad-2024-v2 --location=europe-west1 --project=nature-watch-387210` |

## Cost for the global seed

The estimate before the run was 4,173,850,674 bytes, from [`cookbook/README.md`](../cookbook/README.md). The transfer stored 5,289,882,209 bytes, 223 objects, all of the bytes it found. Storage Transfer Service does not charge for an agentless URL-list transfer. The bucket holds those bytes in `nature-watch-bucket` (EU). The sprout and the PMTiles archive are later steps.

The successful operation started at `2026-10-30T09:58:08Z` and ended at `2026-10-30T10:02:32Z`, 264 seconds. An earlier operation, `transferOperations/transferJobs-cropland-2024-v2-seed-15313645261421247161`, failed with `PERMISSION_DENIED` and copied nothing. The transfer service does not report peak memory. No virtual machine was started for the transfer, and none was left running. The version 1 seed was not changed.

The check `seed-cropland-glad-2024-v2` was submitted at `2026-10-30T11:15:57Z`, reached `RUNNING` at `2026-10-30T11:16:48Z`, and `SUCCEEDED` at `2026-10-30T11:27:11Z`. The process took 619.6 seconds and peaked at 698,060,800 bytes. It checked 223 tiles. Each is `EPSG:4326`, `0.00025°`, uint8, with no nodata flag. Every pixel is `0` or `100`, and `100` appears in the set. The prefix still holds 5,289,882,209 bytes, one copy of each tile, now at the flat file name. Batch reports no virtual machine left for that job. The version 1 seed was not changed.

## cropland 2015–2023 (Crop Years task 02)

The nine recipes `cropland-<year>-v4.yaml` keep the seed in a temporary bucket, `gs://nature-watch-scratch-west1`. There is no separate check job, because the sprout checks every tile.

```bash
python seed/cropland.py transfer --recipe cookbook/recipes/cropland-2015-v4.yaml
python seed/cropland.py manifest --recipe cookbook/recipes/cropland-2015-v4.yaml   # after the transfer
```

`manifest` writes each file's name, size and checksum to `seed-manifest.json` in the year's sprout folder. It stops if a tile is missing. Delete a seed only after its manifest and all 223 sprout records are stored. The expected cost of the whole run is in [`tiles/README.md`](../tiles/README.md).

## buildings 2023

`seed/buildings.py` writes the TEMPO seed and checks both seeds of `cookbook/recipes/buildings-2023-v1.yaml`. The Google seed is written first, by Earth Engine, with [`gee/buildings/export_google.py`](../gee/buildings/export_google.py).

```bash
python gee/buildings/export_google.py plan
python gee/buildings/export_google.py check --box kongoussi
python gee/buildings/export_google.py export --blocks W010N10   # one block first
python gee/buildings/export_google.py export
python gee/buildings/export_google.py status
python seed/buildings.py plan
python seed/buildings.py submit       # after every export is COMPLETED
python seed/buildings.py status
python -m pytest seed cookbook gee buildings
```

- **Google:** one Earth Engine export per 10° block, 145 blocks, to `seeds/buildings/google-temporal/2023/v1/<block>.tif`. Each block is a 40,000 × 40,000 uint8 COG on the sprout grid: mean 2023 `building_presence` × 250, rounded, and 255 where Google has no 2023 data. `check` compares the export image with `buildings/ee_box.py --value mean` on one cached box. On Kongoussi, 17 November 2026, 5 of 33,852 cells differed, each by 1.
- **TEMPO:** Batch job `seed-buildings-2023-v1`, one spot `e2-standard-2` in `europe-west1`. It downloads the 2023 Q4 index, stops if the URL list's SHA-256 differs from the recipe, and fetches the tiles 64 at a time, one zoom 4 Web Mercator tile at a time. Each source tile must be EPSG:3857, 256 × 256 on the zoom 11 grid, float32 with nodata −1, and band 1 must be −1 or 0–1. Band 1 of each group becomes one 32,768 × 32,768 COG at `seeds/buildings/tempo/2023q4/v1/z4-<x>-<y>.tif` (DEFLATE, float predictor, no overviews). A mosaic already stored is skipped, so a retry after preemption resumes.
- **Google check:** the same job checks each block for EPSG:4326, the block's grid, uint8, nodata 255, and no value from 251 to 254. It counts the values.
- Each seed path gets a `summary.json` with the object counts, bytes, the tiles per mosaic, and the Google histogram.

A 16-tile mosaic at 5.8° E 22° N, built on the laptop on 17 November 2026, matched the source band 1 exactly and was 13% of the source bytes.

### Expected cost, written 17 November 2026 before the run

- **Earth Engine:** 60–90 EECU-hours, from [`cookbook/README.md`](../cookbook/README.md). Project `nature-watch-387210` is registered for noncommercial use and is not billed.
- **Batch:** about 4.7 hours to fetch 822,199 tiles at 49 a second, as measured from the laptop, and up to 1 hour to read the Google blocks. About 6 hours of a spot `e2-standard-2` with a 50 GB disk, about $0.15–0.25.
- **Storage in `nature-watch-bucket` (EU):** Google 5–20 GB in 145 objects. TEMPO about 2–6 GB in at most 256 objects, below the 11 GB of source tiles because band 2 is dropped. About $0.20–0.70 a month. Write operations for about 400 objects cost under $0.01.
- **Transfer:** the tiles come from Microsoft's open data server, and traffic into Google Cloud is free. Reading the Google blocks from the EU bucket costs $0.02 a GiB (see the billing check in [`tiles/README.md`](../tiles/README.md#billing-check)).

### Run, 17 November 2026

Approved by the user on 17 November 2026.

| Step | Id | Status | Cancel |
| --- | --- | --- | --- |
| Trial export, block W010N10 | Earth Engine task `TVOYYSMBFPPUR5VT2ZWVEXOY` | `python gee/buildings/export_google.py status` | `earthengine task cancel TVOYYSMBFPPUR5VT2ZWVEXOY` |
| Exports of the other 144 blocks, started about 10:05 UTC | Earth Engine tasks named `buildings-google-2023-<block>` | `python gee/buildings/export_google.py status` | `earthengine task cancel <id>` for each id that `status` lists |
| Batch job, submitted 2026-11-18 06:29 UTC | `seed-buildings-2023-v1` | `gcloud batch jobs describe seed-buildings-2023-v1 --location=europe-west1 --project=nature-watch-387210` | `gcloud batch jobs delete seed-buildings-2023-v1 --location=europe-west1 --project=nature-watch-387210` |

The trial block W010N10 completed at 09:57 UTC: 50,015,473 bytes, 3,022 EECU-seconds. Its header is right: 40,000 × 40,000, origin −10°, 20°, 0.00025°, EPSG:4326, uint8, nodata 255, LZW, five overviews. The approximate maximum is 240. Central Ouagadougou averages 51, a share of 0.21. W010N10 lies wholly inside Google's coverage, which is 63 times its area, so the 145 blocks should use about 53 EECU-hours.

All 145 exports completed by 2026-11-17 23:03 UTC, with none failed. Earth Engine ran two at a time. The Google seed holds 145 objects, 4,985,531,897 bytes, and nothing else. The tasks used 93.5 EECU-hours, above the 53 projected from the trial block and the 60–90 estimate. The noncommercial project is not billed for them.

The Batch job `seed-buildings-2023-v1` ran on one spot `e2-standard-2` from 06:30:42 to 11:45:39 UTC on 18 November 2026 and `SUCCEEDED` on its first attempt. The process took 18,893.5 seconds and peaked at 1,032,814,592 bytes. Fetching and writing TEMPO took 17,595 seconds, and checking the Google blocks about 22 minutes. Batch deleted the machine when the task ended. About 5.3 hours of spot `e2-standard-2` comes to roughly $0.10–0.15.

- **TEMPO:** the URL list matched the recipe's SHA-256. All 822,199 tiles passed the check. 131 mosaics and `summary.json` are in `seeds/buildings/tempo/2023q4/v1/`, 7,333,535,204 bytes. That is above the 2–6 GB estimate: a mosaic with few tiles is still about 16 MB, because cells with no source tile are stored as nodata. It is about $0.19 a month.
- **Google:** all 145 blocks passed. 101,749,685,092 cells are covered and 1,398,072,834 of them are above 0. The highest value is 250, and no cell is 251–254. The 145 blocks and `summary.json` are 4,985,549,911 bytes, about $0.13 a month.
- The first run's histogram wrote a `.tif.aux.xml` beside each Google block. Those 145 objects, about 240 KB, were deleted on 18 November 2026, and the script now turns that off.

## hansen gfc 2025 v1.13

Stats Ledger task 02. The recipe is [`cookbook/recipes/hansen-gfc-2025-v1.yaml`](../cookbook/recipes/hansen-gfc-2025-v1.yaml). There is no script: the seed is a plain copy of the publisher's files.

### The release, read 19 December 2026

- **Release:** `GFC-2025-v1.13`, put online on 16 March 2026 at `gs://earthenginepartners-hansen/GFC-2025-v1.13/`, a public `US` multi-region bucket with requester-pays off. Loss runs from 2001 to 2025. Every release from 2013 on is still in the bucket.
- **Licence:** CC BY 4.0. Wherever the data is displayed, show the credit "Source: Hansen/UMD/Google/USGS/NASA". Cite Hansen et al. 2013, *Science* 342: 850–53. Link to https://glad.earthengine.app/view/global-forest-change, and say that loss is counted only where tree cover in 2000 reached the threshold. The download page asks users to register, but does not require it.
- **The publisher's notes:** pixel counts are a relative indicator, not an area estimate. Loss before 2011 was not reprocessed the way 2011–2025 was, so comparisons across 2011 need care.
- **Grid:** every tile is 40,000 × 40,000 cells, EPSG:4326, 0.00025°, edges on whole degrees. That is the sprout grid. A tile is named by its north-west corner: `10N_010E` is sprout block `E010N00`. Tiles are uint8, LZW, in strips one row high, with no overviews and no nodata flag.
- **Layers kept:**
  - `lossyear`: 0, or 1–25 for 2001–2025. The download page says 1–20, but the files hold 1–25.
  - `treecover2000`: percent 0–100.
- **Layers not copied:** `gain`, `first` and `last`. `datamask` was copied on 22 December 2026 (below).
- **Missing `lossyear` tiles:** v1.12 and v1.13 list 280 `lossyear` tiles but 504 of every other layer. The 224 missing tiles are mostly ocean, and some of them hold land. `10S_180W` (Samoa) and `00N_070E` both had no loss at all in v1.11, so a missing tile means no loss and reads as 0.
- **Read test:** the 4,000 rows from 5° N to 4° N of `lossyear 10N_010E` read from the publisher's bucket over HTTPS in 2.4 s. That is 10.4 MB compressed, about 4.3 MB/s on one connection from the laptop.

### Route, chosen by the user on 19 December 2026

Copy as-is, not read in place and not rewritten as COGs. The ledger reads whole tiles, which line up with the sprout blocks, so row strips cost nothing there. An exact copy can be checked by checksum. A copy also keeps repeated ledger runs off the publisher's bill and keeps the seed in place if the publisher moves the release or turns on requester-pays.

The threshold is 10% `treecover2000`, chosen by the user. It is the closest to the FAO forest definition and keeps savanna woodland. It is a value in the recipe, applied when the ledger reads the tiles. The seed keeps the raw layers.

### Copy, 19 December 2026

```bash
gcloud storage cp -I gs://nature-watch-bucket/seeds/hansen/gfc/2025-v1.13/ < urls.txt
```

`urls.txt` lists the 784 `lossyear` and `treecover2000` objects from the release. The copy ran server-side from 07:05 to 07:16 UTC, at about 100 MiB/s, and the laptop was not on the path.

- **Result:** `gs://nature-watch-bucket/seeds/hansen/gfc/2025-v1.13/` holds 280 `lossyear` tiles (9,191,150,013 bytes) and 504 `treecover2000` tiles (58,875,497,056 bytes), 68,066,647,069 bytes in all, with the publisher's file names.
- **Check:** every object's name, size and CRC32C equals the source listing. The test window, read again from our copy, gives the same counts: 149,910,008 cells without loss, 887,230 with loss in 2025, and 10,089,992 with any loss.
- **Cost:**
  - Writes: under $0.01 for 784 objects, plus about $1.30 of multi-region replication.
  - Storage: about $1.65 a month for 63.4 GiB in the EU bucket.
  - Transfer out of the publisher's bucket: billed to the publisher, because requester-pays is off.
  - Check: one `lossyear` tile downloaded, about $0.002.

### Datamask copy, 22 December 2026

Stats Ledger task 07, for water and Old-growth in the dominant pressure (`sprout/README.md`, "pressure 2015-2025 v1"). Approved by the user on 22 December 2026.

```bash
gcloud storage ls "gs://earthenginepartners-hansen/GFC-2025-v1.13/Hansen_GFC-2025-v1.13_datamask_*.tif" > urls.txt
gcloud storage cp -I gs://nature-watch-bucket/seeds/hansen/gfc/2025-v1.13/ < urls.txt
```

- **Result:** 504 `datamask` tiles, 8,382,109,151 bytes, beside the other layers with the publisher's file names. The copy ran server-side from 14:06 to 14:12 UTC.
- **Check:** every object's name, size and CRC32C equals the source listing.
- **Cost:** about $0.16 of multi-region replication and under $0.01 of writes; storage about $0.20 a month for 7.81 GiB. The transfer out of the publisher's bucket is billed to the publisher.
