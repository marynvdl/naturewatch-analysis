# Oil and gas

Task 01 of the [Oil and Gas parcel](../../naturewatch-app/docs/parcels/oil-and-gas.md): the pipeline, well and
facility sources compared in two windows, the rules chosen by the user, and a sample seed, sprouts and archive for the
[`pipelines`](../cookbook/recipes/pipelines-2026-10-v1.yaml) and
[`oil-gas-sites`](../cookbook/recipes/oil-gas-sites-2026-10-v1.yaml) recipes. The expected global cost is in
[`cookbook/README.md`](../cookbook/README.md#pipelines-2026-10-v1-and-oil-gas-sites-2026-10-v1).

## Run

Use the analysis venv. GDAL 3.13 (Homebrew) and its Python bindings.

```
python oil_gas/seed.py sources       # GEM trackers as GeoParquet
python oil_gas/seed.py facts         # data/oil_gas/facts.json
python oil_gas/seed.py windows       # every source cut to each window
python oil_gas/seed.py osm-counts    # data/oil_gas/osm-counts.csv, osm-keys.csv
python oil_gas/compare.py window niger_delta
python oil_gas/render.py check niger_delta --box nd_forest --zoom 15   # every source over imagery
python oil_gas/sprout.py features permian   # seed rows: data/oil_gas/features/{pipelines,sites}-<name>.parquet
python oil_gas/sprout.py window permian     # sprouts: data/oil_gas/sprout/{pipelines,oil-gas-sites}-<name>.tif
python oil_gas/tiles.py permian             # data/oil_gas/tiles/oil-gas-<name>.pmtiles
python oil_gas/render.py merged permian --box pm_malaga --zoom 15      # the seed rows over imagery
python oil_gas/render.py sample permian --zoom 8 [--year 2000]         # the archive as the map draws it
MAPBOX_ACCESS_TOKEN=... python oil_gas/preview.py   # http://localhost:5173/preview.html
python oil_gas/seed.py global [--upload]    # OGIM layers and block weights; upload every source
python oil_gas/batch.py submit tiles [--pilot <blocks>] [--approved]   # the archive, on Batch (task 03)
python oil_gas/tile_check.py <archive> permian   # its zoom 13 features against the sprouts
python -m pytest oil_gas                    # in its own session
```

Downloads, kept out of git in `data/oil_gas/`:

- `gem/`: the user downloads the trackers through Global Energy Monitor's form. Two zips, unpacked to `goit/` and `ggit/`.
- `ogim/OGIM_v3.1.gpkg` from [Zenodo 24505991](https://zenodo.org/records/24505991), md5 `478d2f29a562cff35c3a477ff36d679b`.
  Zenodo rate-limits it (HTTP 429); the download took about 80 minutes with `curl -C -` resumes.
- `seed-blocks/`: the Energy seed blocks under the windows, copied from
  `gs://nature-watch-bucket/seeds/infrastructure/overture/2026-10-21.0/` (`00N_000E`, 22.5 MB; `30N_110W`, 150.7 MB).

Cutting both windows takes 9.6 s and 0.44 GB peak memory. Each comparison takes about 46 s and 3.2 GB peak memory.

## Sources

| Source | Release | Licence | Holds |
|---|---|---|---|
| GEM Global Oil Infrastructure Tracker | `GEM-GOIT-Oil-NGL-Pipelines-2026-07-21.gpkg` (June 2026 release, corrected 21 July), 43 MB | CC BY 4.0 | 1,926 oil and NGL pipeline segments, 526,925 km; 370 have no route |
| GEM Global Gas Infrastructure Tracker | `GEM-GGIT-Gas-Pipelines-2026-10.gpkg`, 41 MB; `GEM-GGIT-LNG-Terminals-2026-10.gpkg`, 1 MB | CC BY 4.0 | 4,608 gas pipeline segments, 1,298,074 km, 801 with no route; 1,273 LNG terminal units |
| OGIM v3.1 | Zenodo, 24 November 2026, 3.79 GB GeoPackage | CC BY 4.0 | 19 layers, 7.6 million records (below) |
| Overture `base/infrastructure` | `2026-10-21.0`, from the Energy seed | ODbL | `utility/pipeline` lines with OpenStreetMap tags; storage tanks; no wells |

**GEM pipelines.** Every segment has a project and segment name, fuel, status, owner, parent, start year, length, route
type and route accuracy. By status, oil then gas: operating 387,717 and 955,786 km; construction 14,063 and 57,353;
proposed 24,918 and 123,657; cancelled 59,654 and 99,527; shelved 10,762 and 38,967; idle or idled 4,471 and 11,852;
mothballed 7,340 and 6,637; retired 18,001 and 4,296. Route accuracy is "very high (within meters)", high, medium, low,
"very low (straight line/schematic)" (gas only, 970 segments, 89,581 km) or "no route". The LNG terminals also carry
owner, operator, capacity and the year each stage started.

**OGIM v3.1 layers.** Wells 4,537,369; pipelines 1,858,109 (2,595,746 km); production 871,458 (a table of US
production by well or lease); tank batteries 132,220; equipment and components 98,047; flaring detections 27,396;
fields 17,742; injection and disposal 14,209; compressor stations 12,156; gathering and processing 10,396; ML well pads
8,992; stations other 8,468; offshore platforms 3,903; petroleum terminals 3,661; licence blocks 2,833; basins 709;
refineries 692; LNG facilities 547. Every record has a country, a source reference and date, a facility type and
status, an operator, `OGIM_STATUS` (normalised), and quality scores. Unknown values are `N/A`, `-999` or `1900-01-01`.

- **Wells cover 27 countries.** The United States holds 3,550,528 and Canada 684,975, 94% of all wells. Argentina has
  84,480. Africa has 584: Libya 437, Nigeria 54, Sudan 42, Mozambique 32, Ethiopia 19. By `OGIM_STATUS`: abandoned
  2,213,676, producing 1,063,441, N/A 586,271, inactive 239,178, other 182,098, proposed 85,479, injecting 80,306,
  drilling 37,941, storage 26,261, completed 22,718.
- **Pipelines** cover more widely. The United States has 1,002,293 km and Canada 821,477 km, mostly gathering lines from
  government data; Africa has Algeria 22,408 km, Libya 14,518, Egypt 11,380, Nigeria 9,080, Tunisia 3,524 and South
  Africa 3,127.
- **Flaring detections** carry a source date of 14 September 2026.

**OpenStreetMap.** Most oil and gas pipelines carry no `substance` tag. Some carry `content` or `produce` instead.

| Window | Untagged | Oil, gas, NGL, LPG, hydrocarbons | Water | Other |
|---|---|---|---|---|
| Niger Delta | 402 lines, 2,935 km | 31, 395 km | 2, 0.4 km | |
| Permian | 1,951 lines, 10,660 km | 56, 1,067 km | 11, 54 km | CO₂ 6, 30 km |

Pipelines carry `location` on almost every line and `operator`, `diameter` and `usage` on a few. The windows also hold
storage tanks (558 and 60,573), which OpenStreetMap draws on most Permian well pads.

## Windows

| Window | Bounds | Why |
|---|---|---|
| `niger_delta` | 5.5–7.5°E, 4–6°N | Pipelines, flow stations and flaring, with little government data |
| `permian` | 104–102°W, 31–33°N | Delaware Basin: dense wells and gathering lines from Texas and New Mexico data |

## Comparison

Every source is burnt onto the sprout grid as the sprout will burn it. The share of one source's cells within a distance
of another's cells is its agreement (`oil_gas/compare.py`). Lengths are clipped to the window.

| | Niger Delta | Permian |
|---|---|---|
| GEM, km (operating) | 2,478 (2,033) | 13,284 (10,798) |
| OGIM, km | 3,856 | 91,444 |
| OpenStreetMap oil or gas, km | 252 | 327 |
| OpenStreetMap untagged, km | 2,748 | 9,873 |
| GEM within 100 m / 500 m of OGIM | 14% / 25% | 62% / 86% |
| GEM within 500 m of OpenStreetMap untagged | 12% | 33% |
| OGIM within 500 m of GEM | 15% | 40% |
| OpenStreetMap untagged within 500 m of OGIM | 22% | 56% |
| OpenStreetMap untagged within 500 m / 2 km / 5 km of any oil or gas feature | 50% / 88% / 99% | 93% / 100% / 100% |
| OGIM wells | 36, all offshore | 197,922 |
| OGIM flaring detections | 320 | 3,140 |
| OGIM facilities | 302: 201 stations other, 61 platforms, 25 terminals | 251: 122 compressor stations, 61 stations other |
| OGIM fields | 188 | 0 |
| GEM LNG terminal units | 18 | 0 |

"Any oil or gas feature" is a GEM or OGIM pipeline, an OpenStreetMap oil or gas line, a well, a facility, a flare or a
field.

**Against imagery** (Esri, zoom 15, the check boxes in `boxes.yaml`):

- **Niger Delta.** OpenStreetMap's untagged lines follow cleared corridors through forest and farmland. GEM runs
  parallel to them, 100–200 m off. OGIM's Nigerian lines, from a 2021 source, are straight lines across forest and
  villages with no corridor under them. One visible corridor in `nd_farmland` is in no source.
- **Permian, New Mexico.** OpenStreetMap maps the gathering network in fine detail along visible corridors. GEM's line
  sits on its corridor. OGIM's New Mexico lines are few and come from a 2020 source, off the corridors. OGIM wells sit
  on the visible pads.
- **Permian, Texas.** OGIM's lines from the Railroad Commission (January 2025) follow roads and corridors. They are typed:
  gas gathering 44,310 lines, crude gathering 20,749, crude transmission 5,299, other. Wells fall inside an Odessa
  suburb; most there are plugged. OpenStreetMap draws little in Texas.

**An area with little oil and gas.** In seed block `30S_020E` (Gauteng, Mpumalanga, Free State), 352 untagged
pipelines (647 km) are not tagged with `substance`. 300 km of them lie within about 5 km of an oil or gas feature, but
199 km of those are tagged `content=water`, and others `produce=gas` near Secunda. Read with `content` and `produce`,
about 100 km stays untagged there.

## Decisions

Chosen by the user on 8 December 2026, after the comparison.

- **Pipelines: the union of GEM, OGIM and OpenStreetMap, the best route winning.** Where lines overlap within 500 m,
  the line kept is OpenStreetMap's, then GEM's with high or very high route accuracy, then OGIM's, then GEM's other
  lines. GEM's name, owner, parent, status and start year go on the card of the line kept in its place. Each corridor
  is marked once in the sprout.
- **OpenStreetMap lines:** those tagged for oil or gas in `substance`, `content` or `produce`, and those with none of
  the three within 5 km of an oil or gas feature: a GEM or OGIM pipeline, an OpenStreetMap oil or gas line, a well,
  a facility, a flare or a field.
- **Status:** operating, construction, idle and mothballed pipelines are drawn and go into the sprout. Proposed ones are
  drawn dashed and stay out of the sprout. Shelved, cancelled and retired ones are left out.
- **Wells:** all OGIM wells, abandoned included, with their status on the card.
- **Facilities:** OGIM compressor stations, gathering and processing, refineries, LNG facilities, petroleum terminals,
  other stations, injection and disposal, offshore platforms and tank batteries; GEM LNG terminals; OGIM flaring
  detections. Equipment and components are left out.
- **Fields and licence blocks** are not shown and not in the sprout. Fields are read only for the OpenStreetMap rule.
- **Years: a year selector**, as in Mines. A pipeline's year is GEM's first start year or OGIM's install date; a well's
  is its spud date, else its completion date; a facility's is its install date or GEM's start year. Undated features
  show in every year. 63% of wells are dated (2.85 million), most GEM pipelines, 16% of OGIM pipelines.

## Merge

The user's rule, "where lines overlap within 500 m, the best route wins", was first built as a cut of every part of a
lower-ranked line within 500 m of a higher one. In the Permian that took OGIM from 82,607 km to 44,993 km: a GEM
transmission line's 1 km corridor wiped out the Texas gathering lines that only cross it (one 0.05° cell kept 24 of
807 km). The merge now cuts in pieces of 100 m: a piece goes when a piece of a higher-ranked line lies within 500 m and
runs within 20° of its bearing. Crossing lines stay. The GEM match uses the same pieces: a kept line takes a GEM
segment's attributes when at least half its pieces run beside that segment. Approved by the user on 9 December 2026,
after the pilot on a map.

The joins use bounding-box range joins, since DuckDB 2.0 runs `ST_Intersects` in a join as a nested loop; distances are
in an azimuthal equidistant projection centred on the window.

## Sample

Seed rows, after the rules and the merge (`oil_gas/sprout.py features`):

| | Niger Delta | Permian |
|---|---|---|
| Untagged OpenStreetMap lines kept by the 5 km rule | 402 of 403 | 1,950 of 1,950 |
| Kept km: OpenStreetMap / GEM / OGIM | 2,989 / 1,637 / 3,446 | 10,192 / 6,607 / 55,159 |
| Proposed GEM lines | 4, 228 km | 14, 598 km |
| Kept lines carrying GEM's attributes | 21 | 1,954 |
| Sites | 659: 320 flares, 201 stations, 61 platforms, 36 wells, 25 terminals, 8 GEM LNG units (7 OGIM LNG facilities replaced) | 201,313: 197,922 wells, 3,140 flares, 122 compressor stations |
| Seed GeoParquet | 0.70 MB lines, 0.02 MB sites | 17.8 MB lines, 3.6 MB sites |
| Wall time, peak memory | 2.7 s, 0.30 GB | 17.0 s, 1.06 GB |

Sprouts (`oil_gas/sprout.py window`), uint8 COGs on the stats grid:

| | Niger Delta | Permian |
|---|---|---|
| `pipelines`: bytes, cells, dated cells | 538,739; 361,733; 27,205 | 2,707,019; 3,024,466; 404,369 |
| `oil-gas-sites`: bytes, cells, dated cells | 144,409; 610; 312 | 766,269; 186,327; 136,006 |
| Wall time, peak memory | 1.3 s, 0.81 GB | 2.6 s, 0.94 GB |

Archive (`oil_gas/tiles.py`), zooms 2–13, layers `pipelines`, `sites` and `wells` (wells from zoom 9):

| | Niger Delta | Permian |
|---|---|---|
| Features: pipelines / sites / wells | 615 / 623 / 36 | 42,314 / 3,391 / 197,922 |
| Bytes | 684,360 | 21,865,640 |
| Largest tile | 8,985 (zoom 7) | 267,225 (zoom 9) |
| Wall time, peak memory | 1.6 s, 0.10 GB | 22.5 s, 0.35 GB |

Renders are in `data/oil_gas/renders/`: `check-*` every source over imagery, `merged-*` the seed rows, `sample-*` the
archive. In the first Permian archive the wells covered the window at zoom 8 and hid the pipelines, so the user chose
wells from zoom 9. The user approved the bands, the zooms, the card and the merge on 9 December 2026, after the window
archives on the preview map, drawn in one placeholder colour.

## Task 02

The seeds and the sprouts run as Batch jobs from `oil_gas/batch.py`; its docstring has the commands. A seed block runs
the rules of `oil_gas/sprout.py` on the block and 10 km around it, and keeps the parts of the lines in the block and the
sites in it, so a line crossing a block edge is stored once, in pieces.

The GEM files and OGIM's used layers, sorted by bbox, were written on the laptop (`python oil_gas/seed.py global
--upload`, 136 s, 0.9 GB peak) to `gs://nature-watch-bucket/seeds/pipelines/2026-10/v1/sources/`: 866,595,994 bytes,
of which the wells are 204 MB. `sources.json` there holds the rows and bytes of each file. The block weights are in
`data/oil_gas/block-weights.json` (249 blocks hold a GEM or OGIM feature).

The task 01 window figures above were measured before the last change to the merge. The current code gives the Niger
Delta 361,314 pipeline cells (27,181 dated) and the Permian 3,017,964 (402,982 dated), and the same sites. These are the
figures the global run is checked against.

### Jobs

| Job | What | Output | Status / cancel |
| --- | --- | --- | --- |
| `oil-gas-2026-10-seed-pilot-202612090930` | seed pilot, 00N_000E, 30N_110W, 50N_120W and 30N_100W, spot `e2-highmem-2` | `gs://nature-watch-bucket/seeds/pipelines/2026-10/v1/` and `gs://nature-watch-bucket/seeds/oil-gas-sites/2026-10/v1/` | `gcloud batch jobs describe <job> --location=europe-west1 --project=nature-watch-387210`; cancel with `gcloud batch jobs delete <job> ...` |
| `oil-gas-2026-10-sprout-pilot-202612091317` | sprout pilot; failed in 7 s, before any block: DuckDB had no work folder |  |  |
| `oil-gas-2026-10-sprout-pilot-202612091322` | sprout pilot, the same four blocks, spot `e2-highmem-2` | `gs://nature-watch-bucket/scratch/oil-gas/pilot/` | as above |
| `oil-gas-2026-10-seed-pilot-202612091331` | seed pilot rerun, the same four blocks, after the merge kept each run whole (the first pilot's lines came out in 300–600 m parts on Linux, and were deleted) | the seed paths | as above |
| `oil-gas-2026-10-sprout-pilot-202612091345` | sprout pilot rerun, from the rerun seed (the run before it, `202612091322`, burned the fragmented seed) | `gs://nature-watch-bucket/scratch/oil-gas/pilot/` | as above |
| `oil-gas-2026-10-seed-202612091435` | seed, 648 blocks in 20 tasks, spot `e2-highmem-2`; four tasks failed on a block with a GEM LNG unit and no OGIM site, 537 blocks written | the seed paths | as above |
| `oil-gas-2026-10-seed-202612091450` | seed rerun after the fix: the 111 blocks without a record | the seed paths | as above |
| `oil-gas-2026-10-sprout-202612091458` | sprouts, 648 blocks in 20 tasks, spot `e2-highmem-2` | `gs://nature-watch-bucket/sprouts/pipelines/2026-10/v1/blocks/` and `gs://nature-watch-bucket/sprouts/oil-gas-sites/2026-10/v1/blocks/` | as above |

### Pilot, 9 December 2026

From the rerun jobs `oil-gas-2026-10-seed-pilot-202612091331` (10.6 min with start-up) and
`oil-gas-2026-10-sprout-pilot-202612091345` (2.1 min with start-up).

| Block | Line parts, km built | Sites | Seed bytes, lines + sites | Seed time, peak | `pipelines` cells (dated), COG bytes | `oil-gas-sites` cells (dated), COG bytes | Sprout time, peak |
| --- | --- | ---: | --- | --- | --- | --- | --- |
| 00N_000E | 954; 18,232 | 1,269 | 245,797 + 70,314 | 3.9 s, 0.40 GB | 807,351 (154,473), 4,352,554 | 1,168 (517), 3,519,883 | 103 s, 8.47 GB |
| 30N_110W | 134,380; 253,983 | 658,858 | 35,007,776 + 21,792,559 | 388 s, 2.42 GB | 11,095,597 (1,957,342), 13,179,796 | 616,044 (446,962), 5,496,938 | 117 s, 8.77 GB |
| 50N_120W | 192,966; 315,991 | 579,814 | 28,542,937 + 21,730,514 | 183 s, 2.50 GB | 15,663,764 (13,566,644), 16,595,432 | 470,093 (461,801), 5,138,748 | 114 s, 8.66 GB |
| 30N_100W | 103,722; 334,386 | 1,298,171 | 29,066,768 + 40,870,102 | 582 s, 2.89 GB | 14,786,657 (3,713,765), 17,390,875 | 1,201,857 (556,725), 6,885,808 | 117 s, 8.66 GB |

A sprout takes 50–60 s a block however few its features: most of it is the 40,000 × 40,000 arrays and the COG.

**The first pilot.** Its seed stored cut lines as 300–600 m parts: on Linux, ST_LineMerge left many of a run's 100 m
pieces apart, and parts under `min_part_m` were dropped (the Niger Delta block kept 4,465 km of GEM line, not 4,907).
The merge now cuts each run of kept pieces from the line itself. Those seed blocks and the pilot sprouts were deleted
and both pilots run again.

**Window check.** The pilot seed burned over each window on the window's grid:

| | Niger Delta, window run | Niger Delta, pilot | Permian, window run | Permian, pilot |
| --- | ---: | ---: | ---: | ---: |
| Km built: GEM / OGIM / OpenStreetMap | 1,636 / 3,445 / 2,988 | 1,636 / 3,445 / 2,988 | 6,601 / 55,137 / 10,187 | 6,587 / 55,180 / 10,221 |
| `pipelines` cells (dated) | 361,313 (27,181) | 361,316 (27,168) | 3,017,927 (405,332) | 3,020,532 (402,660) |
| `oil-gas-sites` cells (dated) | 610 (312) | 610 (312) | 186,327 (136,006) | 186,327 (136,006) |

The block sees what lies past the window's edge: in the Permian, 34 km more untagged OpenStreetMap line is within 5 km
of a feature, and lines that run out of the window are merged with what lies beyond. Cut from the pilot's block COGs,
the windows have the same totals (Niger Delta 361,317 pipeline cells, Permian 3,020,527), but cells differ one by one,
in equal numbers each way (Permian sites: 6,145 only in the window run, 6,167 only in the block). 15,610 of the
Permian window's 201,313 sites lie exactly on a cell edge, as their sources round to four decimals, and line vertices
do too: which cell such a point falls in depends on the grid's origin. The global grid is the one that counts.

**Revised estimate.** The four pilot blocks hold 33% of the GEM and OGIM candidate line (4.42 million km) and 53% of
the sites (4.75 million). 345 blocks hold a candidate line or site, and 334 Energy seed blocks hold utility rows.

| Step | Work | Machine and time | Compute | Stored | Storage a month |
| --- | --- | --- | --- | --- | --- |
| Seed | 648 blocks in 20 tasks | spot `e2-highmem-2`, 2–4 task-hours: the pilot's 1,157 s, 0.5–1.2 ms a km of other line, 5 s a block to fetch its Energy seed, and Europe's OpenStreetMap gas networks | about $0.10–0.20 | 0.4–0.7 GB | about $0.01–0.02 |
| Sprouts | about 345 blocks with lines and 250 with sites, at 50–60 s a sprout | spot `e2-highmem-2`, 9–11 task-hours at 9 GB peak | about $0.45–0.55 | 2.7–3.3 GB (3.5–17 MB a COG) | about $0.06–0.08 |

One-off compute is about $0.55–0.75, against the task 01 estimate of $0.35–0.65 for these two steps: the sprouts take
longer than estimated because each one with any feature costs a full block. Storage, with the 0.87 GB of sources, is
about $0.10 a month.

### Run record, 9 December 2026

**Seed.** `oil-gas-2026-10-seed-202612091435` wrote 537 blocks in 9.6 minutes; four of its tasks stopped on a block
with a GEM LNG unit and no OGIM site, whose site query took its column names from the unnamed GEM part. Every part now
names its columns, and `oil-gas-2026-10-seed-202612091450` wrote the other 111 blocks in 2.4 minutes.

| Seed | Blocks with rows | Rows | Bytes | Held |
| --- | ---: | ---: | ---: | --- |
| `pipelines` | 237 | 757,806 | 288,376,586 | built km: OGIM 1,485,065, OpenStreetMap 1,205,819, GEM 879,503; proposed: GEM 148,501, OGIM 5,149; 236,281 parts dated |
| `oil-gas-sites` | 236 | 4,751,315 | 158,784,040 | wells 4,537,369, tank batteries 132,219, flares 27,364, injection 14,207, compressors 12,156, processing 10,396, stations 8,468, platforms 3,903, terminals 3,661, refineries 692, GEM LNG units 618 built and 262 proposed; 2,994,751 dated |

46 task-minutes of block work, 2.9 GB peak memory; the slowest blocks are `30N_100W` (582 s), `30N_110W` (388 s) and
`20N_100W` (357 s).

**Sprouts.** `oil-gas-2026-10-sprout-202612091458`, 63 minutes, 6.9 task-hours of block work, 8.8 GB peak memory;
no block took more than 72 s a sprout. `python oil_gas/batch.py collect` wrote the VRTs and STAC files.

| Sprout | Blocks with a COG | Marked cells | Dated cells | Bytes |
| --- | ---: | ---: | ---: | ---: |
| `pipelines` | 234 | 168,802,797 (`sources`: OGIM only 67,622,642, OpenStreetMap only 58,623,139, GEM only 42,331,023, two or more 226,993) | 69,113,666 | 968,272,188 |
| `oil-gas-sites` | 234 | 4,263,012 (wells 4,089,022, tank batteries 102,404, flares 27,344, other kinds 44,242) | 2,715,575 | 835,530,875 |

**Window check.** Cut from the VRTs, the windows match the pilot cell for cell, since the full run skipped the pilot
blocks: Niger Delta 361,317 pipeline cells (27,168 dated) and 608 site cells; Permian 3,020,527 (402,657) and 186,349.
The window runs give 361,313 and 610, and 3,017,927 and 186,327. The differences are explained under the pilot: what
lies past a window's edge, and points on cell edges. The Permian window run's dated cells vary by about 0.1% from run to
run (405,332 and 404,983 today), as DuckDB numbers the candidate rows in parallel.

**Cost.** About 10–13 spot `e2-highmem-2` task-hours with start-up and the pilots: seed 1.5–3 task-hours, sprouts about
7.6, pilots about 1.5. At about $0.05 a task-hour with its disk, about $0.50–0.65, within the approved $0.55–0.75.
Stored: sources 0.87 GB, seeds 0.45 GB, sprouts 1.80 GB, so 3.1 GB, about $0.07 a month. The pilot's scratch objects
(73 MB) were deleted; the job code (25 MB) stays in `gs://nature-watch-bucket/scratch/oil-gas/code/`.

## Task 03

`oil_gas/batch.py submit tiles` builds `oil-gas.pmtiles` from the two seeds as one task on the places Tippecanoe image
(spot `e2-standard-8`). A seed block holds only what lies in it, so each block is read once. Each layer's features are
written block by block (`oil_gas/tiles.py build_archive`, which the window build also runs), each layer is its own
Tippecanoe run, and tile-join puts the three together. A full run refuses to overwrite the archive or to publish one
that Tippecanoe extended past zoom 13; it sets the immutable cache header and runs a Range check
(`roads/batch.py publish_vector`). The window archives built by `build_archive` have the same tiles as before.

`python oil_gas/tile_check.py <archive> <window>` burns the archive's zoom 13 features with the sprout's own rules on the
sprout grid and compares them cell by cell with the sprout blocks, and counts the sites and wells by kind against the
seed rows in the window. It copies the blocks it needs with `gcloud storage cp` into `data/oil_gas/check/`.

### Jobs

| Job | What | Output | Status / cancel |
| --- | --- | --- | --- |
| `oil-gas-2026-10-tiles-pilot-202612100717` | tiles pilot, 00N_000E, 30N_110W, 50N_120W and 30N_100W | `gs://nature-watch-bucket/scratch/oil-gas/tiles/pilot/oil-gas-00N_000E-30N_110W-50N_120W-30N_100W.pmtiles` | `gcloud batch jobs describe <job> --location=europe-west1 --project=nature-watch-387210`; cancel with `gcloud batch jobs delete <job> ...` |
| `oil-gas-2026-10-tiles-202612100813` | full tiles, 258 blocks, submitted 10 December 2026 | `gs://nature-watch-tiles/oil-gas/2026-10/v1/oil-gas.pmtiles`, config `data/oil_gas/batch/oil-gas-2026-10-tiles-202612100813.json` | as above |

### Run, 10 December 2026

Batch job `oil-gas-2026-10-tiles-202612100813`, one spot `e2-standard-8` task, 08:15–08:33 UTC: 258 seed blocks (237
with lines, 236 with sites), 757,806 pipeline parts, 213,946 sites and 4,537,369 wells.
`gs://nature-watch-tiles/oil-gas/2026-10/v1/oil-gas.pmtiles`, 836,097,146 bytes, zooms 2–13 with nothing past 13.
Fetch 66 s; features 145 s; Tippecanoe 510 s (pipelines 264, wells 217, sites 28); tile-join 197 s; 956 s of task work
(16 minutes run), peak 1.31 GB.

| Zoom | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Tiles | 13 | 34 | 94 | 257 | 734 | 2,029 | 5,668 | 17,781 | 48,345 | 128,024 | 329,330 | 817,409 |
| Bytes | 607,845 | 979,476 | 1,193,144 | 2,171,225 | 3,411,478 | 5,869,522 | 11,322,625 | 35,576,986 | 95,673,827 | 136,266,136 | 205,480,460 | 335,609,362 |
| Largest tile (bytes) | 240,132 | 228,077 | 231,810 | 281,457 | 266,624 | 259,115 | 204,874 | 262,141 | 178,795 | 164,685 | 149,674 | 114,668 |
| Largest `pipelines` | 198,356 | 207,971 | 203,816 | 239,914 | 225,380 | 209,466 | 189,139 | 136,554 | 109,738 | 69,290 | 35,269 | 18,198 |
| Largest `sites` | 41,264 | 40,978 | 41,044 | 40,881 | 40,802 | 49,035 | 42,612 | 14,060 | 24,869 | 9,836 | 4,784 | 2,468 |
| Largest `wells` | | | | | | | | 171,021 | 174,860 | 163,690 | 149,433 | 114,152 |

The largest tile, 281 KB at zoom 5, is under Mapbox's 500 KB limit.

**Drops.** `pipelines` and `sites` lose features at zooms 2–7 only, the shortest lines and the densest sites first (at
zoom 7, 412,274 line and 99,478 site features dropped across tiles), none from zoom 8. `wells` lose the densest at zooms
9–11 (1,229,533, 1,252,633 and 544,006), none at 12 and 13. Zoom 13 is whole.

**Check.** A Range request answers 206 with the immutable cache header, and a GET with `Origin: http://localhost:5173`
returns `Access-Control-Allow-Origin`. The metadata names the three sources' attribution and the `pipelines`, `sites`
and `wells` layers. `tile_check.py`, reading the published archive over HTTP, gives the Niger Delta and the Permian
exactly the pilot's figures below. The user looked at the published archive in `oil_gas/preview.py --remote` over the
Niger Delta, the Permian, Alberta and the North Sea. The tiles scratch is deleted; the job code stays in
`gs://nature-watch-bucket/scratch/oil-gas/code/`.

**Cost.** About 0.3 hours of spot `e2-standard-8` at about $0.08 an hour with its disk: about $0.02–0.03, within the
revised $0.02–0.04 and under the task 01 estimate of about $0.10. The pilot cost under $0.01. Storage: 0.84 GB, about
$0.02 a month, just over the revised 0.55–0.8 GB: lines outside the pilot blocks are longer, and the wells keep more
features at zoom 11.

### Pilot, 10 December 2026

The four task 02 pilot blocks: 432,022 pipeline parts, 132,097 sites and 2,406,015 wells, 57%, 62% and 53% of the
seeds. 316,204,185 bytes, zooms 2–13 with nothing past 13. 5.9 minutes on the machine (7 with start-up): fetch 6 s,
features 64 s, Tippecanoe 215 s (wells 128 s), tile-join 44 s; peak 0.66 GB.

| Zoom | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Tiles | 4 | 5 | 8 | 12 | 33 | 88 | 286 | 973 | 3,355 | 11,496 | 39,354 | 128,516 |
| Largest tile (bytes) | 240,650 | 237,978 | 223,779 | 278,524 | 266,624 | 259,115 | 194,658 | 262,141 | 178,795 | 166,531 | 57,347 | 30,813 |
| Largest `pipelines` | 199,048 | 196,683 | 204,486 | 237,010 | 225,380 | 209,466 | 189,139 | 114,252 | 52,211 | 24,147 | 12,100 | 6,108 |
| Largest `sites` | 41,311 | 40,809 | 41,001 | 40,834 | 40,802 | 49,035 | 42,612 | 14,060 | 24,869 | 9,836 | 4,784 | 2,468 |
| Largest `wells` | | | | | | | | 171,021 | 174,860 | 165,703 | 54,992 | 30,435 |

**Drops.** From each layer's Tippecanoe `strategies`, before the join. `pipelines` and `sites` lose features at zooms
2–7 only (the shortest lines and the densest sites first: at zoom 7, 345,679 line and 113,436 site features dropped
across tiles), none from zoom 8. `wells` lose the densest at zooms 9 and 10 (571,032 and 588,603), none from 11. Zoom
13 is whole.

**Sprout check.** The zoom 13 features in each window, burned with `burn_pipelines` and `burn_sites` on the sprout grid,
against the sprout blocks. "Next to" counts the cells marked on one side only that touch a cell the other side marks.

| Window | Layer | Sprout cells | Tile cells | In both | Only one (next to the other) | Value differs | `since` differs |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Niger Delta | `pipelines` | 361,317 | 361,359 | 351,734 | 19,208 (19,208) | 92 | 4 |
| Niger Delta | `oil-gas-sites` | 608 | 610 | 585 | 48 (48) | 0 | 0 |
| Permian | `pipelines` | 3,020,527 | 3,020,317 | 2,973,027 | 94,790 (94,725) | 1,179 | 784 |
| Permian | `oil-gas-sites` | 186,349 | 186,330 | 179,241 | 14,197 (14,197) | 1 | 117 |

The tiles are simplified (`--simplification=4`, about 5 m at zoom 13) and quantised to about 1 m, so a line or point
near a cell edge marks the cell beside the sprout's; task 02 found 15,610 of the Permian sites on cell edges. Where the
`sources` or `since` of a shared cell differ, two lines of different sources or years meet in it or next to it. Two
short OGIM lines in the Permian come out of zoom 13 as points.

Sites and wells by kind in the window, the archive's copies in two tiles counted once: the Niger Delta matches the seed
in every kind. The Permian matches in every kind but the wells: 197,905 against 197,922, as 16 seed wells sit at the
same place as another with the same attributes and draw as one; one is not traced.

Renders in `data/oil_gas/renders/sample-*-oil-gas-00N_000E-30N_110W-50N_120W-30N_100W*.png` (not committed): the
Permian and Niger Delta at zoom 8, the Permian also in 2000, `pm_malaga` and `nd_forest` at zoom 13, and Alberta at
zoom 7.

**Revised estimate.** The world has about 1.8 times the pilot's rows. Low zooms are capped by the tile size, and
outside the pilot blocks lines are longer and sparser: 12–20 minutes of task work. One spot `e2-standard-8` task, about
$0.02–0.04 with its disk, under the task 01 estimate of about $0.10. The archive is about 0.55–0.8 GB (the pilot's
layers scaled by their share of the seeds), about $0.02 a month. The pilot cost under $0.01.
