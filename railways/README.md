# Railways

Scripts for the railways part of the Transport layer: one read of Overture `transportation` segments for rail, a `railways` sprout on the stats grid, and a raster PMTiles archive. The recipe is [`cookbook/recipes/railways-2026-10-v1.yaml`](../cookbook/recipes/railways-2026-10-v1.yaml), and `rules.py` reads its rules from it. The parcel is `docs/parcels/transport.md` in naturewatch-app.

Task 01 ran these on the laptop for two windows. The user approved the rules on 4 December 2026: main lines only, `unknown` kept only for its abandoned, disused or under-construction parts, tunnel parts left out, the status values, the encoding with the status at every zoom, and a separate archive beside the roads one.

## Run

```
python railways/seed.py all          # every rail segment in each window: data/railways/raw/<name>.parquet
python railways/seed.py schema       # data/railways/schema-classes.csv, schema-flags.csv, schema-filled.csv
python railways/seed.py seed         # the window seeds: data/railways/seed/<name>.parquet
python railways/seed.py count        # data/railways/count.json: kept rail rows per 10° block, subtype and class columns only
python railways/sprout.py window gauteng                       # data/railways/sprout/gauteng.tif
python railways/tiles.py gauteng                               # data/railways/tiles/railways-gauteng.pmtiles
python railways/render.py check gauteng --bbox 27.99 -26.22 28.10 -26.08 --zoom 13   # segments by status over imagery
python railways/render.py sample gauteng --rail data/railways/tiles/railways-gauteng.pmtiles --zoom 8   # over the roads archive
python -m pytest railways
```

The global seed and sprout are Batch jobs in `europe-west1`, built on the roads helpers as `energy/batch.py` is:

```
python railways/batch.py submit seed --pilot 30S_020E,50N_010E [--approved]    # one task a block; prints the job, submits only with --approved
python railways/batch.py submit sprout --pilot 30S_020E,50N_010E [--approved]  # to the scratch prefix
python railways/batch.py submit seed --approved                                # every block, at most 20 tasks
python railways/batch.py submit sprout --approved                              # after every seed block has a record
python railways/batch.py collect                                               # the VRT and STAC files
python railways/batch.py records seed|sprout [--pilot]                         # totals from the records so far
```

The container has no PyYAML, so a submit uploads the recipe as JSON beside the YAML, and `rules.py` reads that copy when it is there.

`boxes.yaml` names the two 2° windows, `gauteng` (27–29°E, 27–25°S) and `trans-gabon` (11.5–13.5°E, 1.5°S–0.5°N), and the check boxes inside them. Overture is read with DuckDB from its public bucket, only the row groups whose bbox meets the window. Imagery is Esri World Imagery, cached in `data/railways/imagery/`. The sample renders draw the published roads archive in grey beneath.

## Schema

Rail segments in the windows, km clipped to the window:

| Class | Gauteng segments | Gauteng km | Trans-Gabon segments | Trans-Gabon km |
| --- | ---: | ---: | ---: | ---: |
| `standard_gauge` | 6,553 | 5,660.4 | 78 | 371.0 |
| `unknown` | 1,315 | 985.5 | – | – |
| `light_rail` | 22 | 8.3 | – | – |
| `monorail` | 3 | 2.7 | – | – |

No `narrow_gauge`, `subway`, `tram` or `funicular` in either window.

Overture puts OpenStreetMap abandoned and disused railways in class `unknown` with a rail flag. Of Gauteng's 1,315 `unknown` segments, 732 are `is_abandoned` (853 km unclipped, 728 km in the window) and 563 `is_disused` (255 km). The other 20, 2.5 km, are a model railway club, a plinthed locomotive, three short pieces `is_under_construction`, and short spurs. Two `standard_gauge` segments are `is_abandoned` (7.2 km). Gauteng has 52 km of `standard_gauge` `is_tunnel`, most of it the Gautrain between Park Station, Rosebank and Sandton; the Trans-Gabon 0.5 km.

A flag often covers part of a segment (`between`): in Gauteng, 84 of 797 abandoned flags, 83 of 617 disused, and 95 of 106 tunnel flags. Names are rare (56 of 6,553 `standard_gauge` segments in Gauteng, 2 of 78 in Gabon). Every segment has an OpenStreetMap way id. `routes` is empty.

## Rules

- **Kept.** `standard_gauge` and `narrow_gauge`, and the parts of an `unknown` segment under `is_abandoned`, `is_disused` or `is_under_construction`.
- **Status.** 3 working, 2 disused, 1 abandoned, by part. Abandoned wins over disused where both cover a part. Under construction is working: the land is cleared.
- **Tunnels.** Parts under `is_tunnel` are not burned. Bridges and covered track are.

Checked against imagery in the check boxes, at zoom 13–16: the three abandoned lines (north, west and south of Pretoria) are still embankments, fenced strips or tree lines; the disused line east of Pretoria keeps its corridor; the Gautrain tunnel runs under the suburbs with nothing at the surface; the Trans-Gabon at Lastoursville is a wide cleared strip with a yard.

## Seed and sprout

**Seed.** The kept segments with Overture `id`, `class`, `rail_flags` as Overture gives them, the primary name, the first OpenStreetMap record without its version, `bbox` and geometry. The status and the tunnel cut are redone from the flags, so a rule change needs no new read.

**Sprout.** One `uint8` band `status` on the stats grid, EPSG:4326 at 0.00025°. Each kept segment is cut into parts by its flags (`rules.pieces`, cut at the fraction of the line's planar length as Shapely's `substring` does, in numpy so the Batch container needs no Shapely), and the parts are burned all-touched in ascending status, so the highest wins. No nodata.

## Tiles

512 px palette PNG, zooms 0–11, a separate archive beside the roads one. One rule at every zoom: red = status × 16 + shade. Status is the highest under the pixel. The shade is 1–8, spaced in √(share / 0.1), with any rail at least 1; at zoom 11 it is 8. A parent's share is the mean of its children's and its status the highest. `tiles.py` reuses the roads render (`roads/tiles.py layer`, whose `max` code on a one-band sprout decodes back to the status) and pyramid, and has the `reduce`, `encode` and root save and load that `tiles/shards.py` needs for the global build.

Share curves of 0.1 and 0.05 gave renders that could not be told apart at zooms 5–8. 0.1 matches power lines.

## Sample

| | Gauteng | Trans-Gabon |
| --- | ---: | ---: |
| Raw read | 7,893 rows, 2,763,986 bytes, 149 s, peak 1.6 GB | 78 rows, 92,089 bytes, 55 s, peak 1.8 GB |
| Seed | 7,851 rows, 2,177,720 bytes | 78 rows, 67,690 bytes |
| Sprout cells: working, disused, abandoned | 136,208, 7,285, 28,706 | 15,920, 0, 0 |
| Sprout COG | 213,385 bytes; burn 0.8 s, peak 0.8 GB | 92,215 bytes |
| Archive | 169 tiles, 292,282 bytes, largest 9,228 (zoom 10); 4.3 s, peak 0.3 GB | 45 tiles, 44,847 bytes; 1.0 s |

Bytes per zoom, Gauteng: z0–4 under 1.2 kB a tile, z5 2.0 kB, z6 4.7 kB in 2 tiles, z7 9.2 kB in 2, z8 17.6 kB in 4, z9 37.9 kB in 13, z10 81.6 kB in 37, z11 135.1 kB in 105.

Renders, in `data/railways/renders/`: Gauteng at zooms 4, 8 and 11 (Johannesburg), and the Trans-Gabon at zoom 6. Rail reads apart from the grey roads at every zoom, abandoned lines stay yellow beside the working red at zooms 4 and 8, and the Trans-Gabon shows plainly among the logging roads.

## Global count

`seed.py count` read only the `subtype` and `class` columns (about 125 MB; the four `bbox` columns are 4.8 GB) in 179 s at a peak of 2.6 GB, and placed each row in the block of its row group's bbox centre from the footers. Rail rows in release `2026-10-21.0`: 1,480,724 `standard_gauge`, 30,801 `narrow_gauge`, 400,060 `unknown`, 58,889 `tram`, 56,992 `subway`, 17,806 `light_rail`, 3,168 `monorail`, 1,392 `funicular`. Row groups are large, so the per-block counts are coarse. The expected cost is in [`cookbook/README.md`](../cookbook/README.md#railways-2026-10-v1).

## Global run (task 02)

**Seed pilot.** Submitted at 17:28 UTC on 4 December 2026 as `railways-2026-10-seed-pilot-202612041727`: one spot `e2-standard-4` task for each of `30S_020E` (holding the Gauteng window) and `50N_010E` (the densest rail block). It writes to the seed path, as the full run would. The job ran 3 min 16 s.

| Block | Rows | Bytes | Query | Peak | By flag |
| --- | ---: | ---: | ---: | ---: | --- |
| `30S_020E` | 16,004 (12,792 standard, 28 narrow, 3,184 unknown) | 4,933,017 | 32.6 s | 2.7 GB | 1,708 abandoned, 1,475 disused, 7 under construction, 136 tunnel |
| `50N_010E` | 153,972 (92,784 standard, 3,920 narrow, 57,268 unknown) | 35,887,358 | 187.8 s | 4.9 GB | 33,059 abandoned, 24,457 disused, 630 under construction, 3,929 tunnel |

**Sprout pilot.** Submitted at 17:33 UTC as `railways-2026-10-sprout-pilot-202612041733`: one spot `e2-highmem-2` task a block, reading only its own seed block, to `gs://nature-watch-bucket/scratch/railways/railways-2026-10-v1/pilot/`. The job ran 32 s of tasks.

| Block | Pieces | Cells: working, disused, abandoned | COG bytes | Block time | Peak |
| --- | ---: | --- | ---: | ---: | ---: |
| `30S_020E` | 16,114 | 581,351, 49,116, 83,911 | 2,463,516 | 11.1 s | 2.8 GB |
| `50N_010E` | 155,394 | 2,961,996, 295,449, 827,770 | 4,744,279 | 23.8 s | 3.1 GB |

**Check against task 01.** The Gauteng window cut from the pilot COG matches the task 01 sprout in all 64 million cells but 3, where task 01 has a cell (two working, one disused) and the pilot none. The window's 7,851 seed rows are in the pilot seed with the same geometry and flags, and the laptop burns them onto the whole block grid exactly as task 01. The 3 cells each hold only the end of a segment lying exactly on a cell edge (28.27425°E, 26.3955°S, 27.6625°E are grid lines), where the all-touched burn is a tie that the laptop (ARM) and the Batch machine (x86) round apart. Over the whole block, the laptop and the pilot differ in 7 of 714,378 rail cells.

**Revised cost, from the pilots.** For approval before the full jobs. Spot prices about $0.07 an hour for `e2-standard-4` and $0.045 for `e2-highmem-2`. The seed's time is the read of every segment row group that meets a block, rail or not: scaled by the footer rows (353 million), the two pilot blocks give 5,600–6,000 s of query worldwide. The 32-CPU quota runs 8 seed or 16 sprout machines at once, which lengthens the wall time, not the cost.

| Step | Work | Machine and time | Compute | Stored | Storage a month |
| --- | --- | --- | --- | --- | --- |
| Seed | 648 blocks in 20 tasks; about 1.6 hours of query, about 1 s an empty block, a few minutes of start-up a task | spot `e2-standard-4`, 2.5–3.5 task-hours, 30–45 minutes of wall time | about $0.18–0.25 | 0.45–0.6 GB (233–308 bytes a row, about 1.9 million rows) | about $0.01 |
| Sprout | 648 blocks in 20 tasks; about 330 with rail in or beside them at 10–25 s each, the rest a record only | spot `e2-highmem-2`, 100 GB `pd-standard`, 2–3 task-hours, 15–30 minutes of wall time | about $0.08–0.15, plus about $0.01 of disk | 0.1–0.3 GB (1.2–3.4 bytes a rail cell, 50–85 million cells) | under $0.01 |

One-off compute about $0.27–0.41, against $0.20–0.50 for these two steps in the task 01 estimate. Both pilots used about 10 machine-minutes, under $0.02. The full seed skips the two pilot blocks. The pilot COGs in the scratch prefix are deleted after the full run.

**Seed, all blocks.** Approved by the user on 4 December 2026 with the revised cost above. Submitted at 17:50 UTC as `railways-2026-10-seed-202612041750`: 20 tasks, 648 blocks (1–238 a task), spot `e2-standard-4`, 50 GB disk, up to 3 retries a task. The two pilot blocks are skipped. It writes `gs://nature-watch-bucket/seeds/railways/overture/2026-10-21.0/`.

```
gcloud batch jobs describe railways-2026-10-seed-202612041750 --location=europe-west1 --project=nature-watch-387210
gcloud batch tasks list --job=railways-2026-10-seed-202612041750 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete railways-2026-10-seed-202612041750 --location=europe-west1 --project=nature-watch-387210   # cancel
python railways/batch.py records seed
```

Seed result: the job ran 14 min 17 s, 17:51–18:05 UTC, every task succeeding first time. 648 records, 223 blocks with rows. 1,888,119 rows in 518,696,339 bytes, 5,935 s of query in all, peak 6.8 GB. By class: 1,480,724 `standard_gauge` and 30,801 `narrow_gauge`, the task 01 count exactly, and 376,594 `unknown` with a kept flag (of 400,060). Rows with each flag on some part: 229,823 abandoned, 142,046 disused, 53,624 tunnel, 10,392 under construction.

**Sprout, all blocks.** Submitted at 18:08 UTC as `railways-2026-10-sprout-202612041808`: 20 tasks, 648 blocks (5–96 a task), spot `e2-highmem-2`, 100 GB `pd-standard`, up to 3 retries a task. It writes `gs://nature-watch-bucket/sprouts/railways/2026-10/v1/blocks/`.

```
gcloud batch jobs describe railways-2026-10-sprout-202612041808 --location=europe-west1 --project=nature-watch-387210
gcloud batch tasks list --job=railways-2026-10-sprout-202612041808 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete railways-2026-10-sprout-202612041808 --location=europe-west1 --project=nature-watch-387210   # cancel
python railways/batch.py records sprout
```

Sprout result: the job ran 7 min 14 s, 18:09–18:17 UTC, every task succeeding first time. 648 records, 223 blocks with a COG, 488,061,406 bytes. 102,574,500 rail cells: 79,131,769 working, 5,714,839 disused, 17,727,892 abandoned. 1,961,761 pieces burned from 1,892,364 segment reads (a segment that crosses a block edge is read by both blocks). Block time 2,373 s in all (100 s of seed fetches), peak 3.3 GB. `collect` wrote `railways-2026-10.vrt` and the STAC files `collection.json` and `railways-2026-10-v1.json`, and the pilot files in the scratch prefix were deleted.

**Check.** The two windows cut from the VRT, against the task 01 sprouts:

| Window | Working | Disused | Abandoned | Cells that differ |
| --- | --- | --- | --- | ---: |
| Gauteng | 136,206 (task 01: 136,208) | 7,284 (7,285) | 28,706 (28,706) | 3 |
| Trans-Gabon, across `10S_010E` and `00N_010E` | 15,920 (15,920) | 0 | 0 | 0 |

The 3 Gauteng cells are the pilot's: segment ends lying exactly on a grid line, a tie the laptop and the Batch machine round apart. No window cell is added along an edge: no segment stored outside a window reaches into it in a cell task 01 did not already mark.

**Cost.** At spot prices of about $0.07 an hour for `e2-standard-4` and $0.045 for `e2-highmem-2`:

| Step | Machine time | Compute |
| --- | --- | ---: |
| Pilots | about 10 machine-minutes | under $0.02 |
| Seed | 1.66 task-hours on the machines, about 2.3 machine-hours with boot | about $0.16 |
| Sprout | 0.72 task-hours, about 1.4 machine-hours with boot | about $0.06 |
| Standard disk, 100 GB a sprout machine | about 140 GB-hours | about $0.01 |

About $0.25 in all, inside the approved $0.27–0.41 and the task 01 estimate. Reading Overture and the seed inside the region cost nothing; the checks copied about 15 MB out. The seed is 0.52 GB, as estimated. The sprout is 0.49 GB against 0.1–0.3 GB: 4.8 bytes a rail cell on average, as sparse lines compress worse than the dense pilot blocks (1.2–3.4). Storage is about $0.012 a month for the seed and $0.011 for the sprout at $0.023 per GB.
