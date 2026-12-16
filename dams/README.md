# Dams: records, years and barriers

Task 01 of the Dam Years parcel (`../naturewatch-app/docs/parcels/dam-years.md`): the dam model and the free year sources, sampled on the laptop. Nothing is written to a bucket or to Supabase. The draft recipe is `cookbook/recipes/dam-records-v2.yaml`. It reads the v3 dam features of `water/` and changes nothing there.

## Run

```
python dams/features.py za              # South Africa's six 10° blocks through the v3 dam rules
python dams/model.py kruger             # dam_id, one point per dam; also orange, laos, za
python dams/barrier.py kruger           # barrier signals and class
python dams/render.py dam kruger osm:w487144028
python dams/render.py map kruger --bbox 31.55 -25.55 31.95 -25.3 --zoom 10
python dams/sources.py wikidata         # every Wikidata dam and reservoir with a coordinate
python dams/sources.py wikipedia        # the South Africa and Laos list pages
python dams/match.py wikidata gdw       # also kruger, orange, laos, za
python dams/match.py wikipedia za
python dams/match.py register-za za     # the register file, downloaded by hand (below)
python dams/match.py register us        # registers with positions against Global Dam Watch; also no
python dams/properties.py               # card gaps each source fills
python dams/gsw.py kruger               # first year with water, Global Surface Water
python -m pytest dams                   # in its own session
```

The data sits in `data/dams/` (not committed):

| Path | Bytes | What |
|---|---|---|
| `seed/{infra,water}/` | 116 MB | the v3 seed blocks `30S_010E`–`40S_030E`, copied once from the bucket (under $0.02 of egress) |
| `wikidata/` | 34 MB | `items.csv`, `names.csv` and `record.json` |
| `wikipedia/` | 72 KB | the list pages' wikitext, with their revision ids |
| `registers/za/` | 684 KB | `List of Registered Dams Jul2025.xlsx` |
| `registers/us/` | 70 MB | `nid.csv` from `https://nid.sec.usace.army.mil/api/nation/csv`, updated 11 December 2026 |
| `registers/no/` | 88 MB | NVE `VassdragsreguleringVannkraft` layers 5 (dams) and 9 (reservoirs) as GeoJSON, fetched 14 December 2026 |
| `registers/br/` | 14 MB | SNISB annex to the 2024/2025 dam safety report |
| `gsw/tiles/` | | one Global Surface Water tile per year |

## Sources

| Source | Release | Licence | Rows | What it gives |
|---|---|---|---|---|
| Global Dam Watch v1.0 | 2024 | CC BY 4.0 | 41,145 dams | `YEAR_DAM` (15,229), `PRE_YEAR` "built before" (2,518 more), `DAM_TYPE`, `INSTREAM`, `DOR_PC` |
| OpenStreetMap via Overture | `2026-10-21.0` | ODbL | | `start_date` (68 of 9,263 dams in the South Africa blocks), `wikidata` on infrastructure dams (89) |
| Wikidata | fetched 12 Dec 2026 from the QLever mirror | CC0 | 111,719 dams and reservoirs, 320,067 names | a date on 12,175: inception 11,112, service entry 2,096, official opening 375; height, volume, operator, owner, river, use, English article |
| English Wikipedia lists | revisions 1340076904 (South Africa), 1348060165 (Laos) | CC BY-SA 4.0 | 124 rows (South Africa) | year completed, wall height, coordinate. The Laos page is prose with links. |
| South Africa, List of Registered Dams | July 2025, Department of Water and Sanitation, Dam Safety Office | government publication, no licence stated | 5,710 | completion year (4,578), wall height, capacity, purpose, dam type, owner group (A agriculture 4,563, M municipal, W the department, O other). No coordinates. |
| United States, National Inventory of Dams | 11 December 2026, US Army Corps of Engineers | US government work, public domain | 92,706 (92,545 with a position) | `Year Completed` (73,605), name, river, owner, purposes, height, storage |
| Norway, NVE dams | 14 December 2026, NVE map service `VassdragsreguleringVannkraft` | NLOD 1.0 | 3,172 dams, 1,542 reservoirs | `idriftsattAar`, year in service (2,868 dams); purpose, owner, reservoir polygons with their own year |
| Brazil, SNISB | annex to the 2024/2025 report, to 31 December 2024 | no licence stated | 28,085, all with a position | no build year: `Fase_da_Vida_Data_Inicio` is when the current phase began, 1,026 of them in 2020, so it reads as a registration date. Left out. |
| JRC Global Surface Water, yearly classification | 1984–2020 on the JRC open data server, 2021 in `gs://global-surface-water` | CC BY 4.0, © European Union 1995–2021 | | water or not per 30 m cell per year |

The Department of Water and Sanitation site refuses automated requests (HTTP 403), so the register was downloaded by hand from <https://www.dws.gov.za/DSO/Publications.aspx>.

## Dam id

`gdw:<GDW_ID>`, else `osm:<reservoir osm_id>`, else `osm:<wall osm_id>`. A wall takes the id of the largest reservoir it touches (within 0.0001°), else its matched Global Dam Watch dam. An OpenStreetMap reservoir touched by a wall matched to a Global Dam Watch dam takes that dam's id.

| | Kruger | Orange | Laos | South Africa blocks |
|---|---|---|---|---|
| shapes: reservoirs, walls, Global Dam Watch points | 430, 283, 47 | 424, 220, 41 | 1,765, 284, 33 | 25,115, 9,263, 1,887 |
| dams | 444 | 490 | 1,858 | 26,642 |
| with a Global Dam Watch id | 50 | 41 | 33 | 1,887 |
| walls touching 2+ reservoirs (go to the largest) | 3 | 11 | 21 | 258 |
| reservoirs with 2+ walls (saddle dams, one id) | 5 | 9 | 11 | 454 |
| dams with 2+ reservoirs | 5 | 1 | 0 | 89 |
| OpenStreetMap reservoirs between 2+ Global Dam Watch dams | 0 | 0 | 0 | 0 |
| a wall without water | 19 | 67 | 93 | 1,634 |
| a reservoir without a wall or Global Dam Watch point | 162 | 267 | 1,568 | 17,342 |
| a Global Dam Watch point only | 1 | 2 | 0 | 46 |

The South Africa blocks reach into Namibia, Botswana, Zimbabwe, Mozambique, Lesotho and Eswatini; 23,056 of the dams lie inside South Africa (geoBoundaries ADM0). Model run: under 4 s and 360 MB for the blocks.

## One point per dam

The point is the largest reservoir's pole of inaccessibility (`shapely.ops.polylabel`), else the middle of the longest wall, else the Global Dam Watch point. In v3 a reservoir without a wall has no dot: 17,342 dams in the South Africa blocks.

Proposed rule: the point is drawn to the last zoom at which its reservoir is under 4 px across (the side of a square of its area, 512 px tiles), and at least to zoom 9. Thresholds:

| Zoom | Equator | 30° | 60° |
|---|---|---|---|
| 10 | 0.094 km² | 0.070 km² | 0.023 km² |
| 11 | 0.023 km² | 0.018 km² | 0.006 km² |
| 12 | 0.006 km² | 0.004 km² | 0.0015 km² |
| 13 | 0.0015 km² | 0.0011 km² | 0.0004 km² |

The tiles can carry this as each point's Tippecanoe `maxzoom`, so the map needs no filter. Point counts by last zoom, South Africa blocks: 9: 3,369; 10: 5,759; 11: 11,097; 12: 2,637; 13: 3,780.

Renders in `data/dams/renders/map-{kruger,orange}-z{7,10,13}.png`: at zoom 7 every dam is a dot; at 10 the small farm dams are dots and the larger reservoirs fills; at 13 almost only fills.

## Barrier

Signals: Global Dam Watch `DAM_TYPE` (Lock and Low Permeable Dam come from GROD, Yang et al. 2022), `INSTREAM` (against a RiverATLAS reach), `DOR_PC`; whether the dam has an OpenStreetMap wall; whether a wall or reservoir meets an Overture stream or river line (only where a window read holds the lines).

Imagery check of 20 dams (`data/dams/renders/dam-*.png`):
- The Global Dam Watch Low Permeable Dams on the Orange (gdw:41042, gdw:41043) and in Kruger (gdw:40796) are weirs across the river, partial. gdw:40795 is marked Low Permeable, but its matched OpenStreetMap wall belongs to the storage dam beside the river: a match error of the 1 km rule.
- Global Dam Watch Offstream dams in Kruger (gdw:29543, gdw:32471) are storage dams beside the river.
- Of 8 OpenStreetMap dams whose wall and water meet no stream line, 4 have a wall across a drainage line OpenStreetMap does not map (Orange w662907068, w588504364, r7963949; Laos w28375578). One Laos reservoir (w374695890) is a bunded pond among paddies, truly offstream. A first rule that called these offstream was dropped.

Proposed rule:

| Class | Rule |
|---|---|
| partial | Global Dam Watch Lock or Low Permeable Dam |
| offstream | Global Dam Watch Offstream |
| full | Global Dam Watch Dam or Lake Control Dam, instream; an OpenStreetMap dam with a wall; an OpenStreetMap reservoir without a wall that meets a stream or river line |
| unknown | an OpenStreetMap reservoir without a wall that meets no line, or where no lines are read |

| | full | partial | offstream | unknown | weirs in `works` |
|---|---|---|---|---|---|
| Kruger | 319 | 2 | 17 | 106 | 74 |
| Orange | 223 | 2 | 10 | 255 | 97 |
| Laos | 497 | 0 | 5 | 1,356 | 25 |
| South Africa blocks (no stream lines read) | 8,690 | 27 | 583 | 17,342 | 1,746 |

Weirs are the main partial barriers. They stay in `works` rather than becoming dams, and on 14 December 2026 the user chose to count every OpenStreetMap weir as partial, which makes South Africa's partial barriers 1,773 rather than 27. A global stream test would need stream lines in the build, such as the Overture `base/water` streams or HydroRIVERS.

## Years and properties

Matching (`dams/match.py`): a wall's `wikidata` tag; else a source name equal to a dam name after generic words are cut (dam, reservoir, barrage, presa, ...), one inside the other, or a similarity of at least 0.85, within 5 km of one of the dam's shapes; else, for an unnamed dam, the nearest item within 0.5 km of its wall or point.

| | matched | years gained | of which beyond Wikidata | agrees with Global Dam Watch (same year, within 2) |
|---|---|---|---|---|
| Wikidata, worldwide against Global Dam Watch | 10,547 (6,995 by name, 3,552 near) | 831 (769 near) | | 798 and 1,177 of 1,662 |
| Wikidata, South Africa blocks | 348 (83 tag, 246 name, 19 near) | 41 | | 28 and 52 of 115 |
| Wikidata, Kruger, Orange, Laos | 28, 4, 24 | 3, 0, 0 | | |
| Wikipedia list, South Africa | 110 of 124 rows | 18 | 1 | 14 and 29 of 86 |
| Register, South Africa | 657 of 5,710 rows (621 by a unique name, 36 by name and river); 475 ambiguous | 347 | 325 | 43 and 89 of 237 |

Hand check: 20 Wikidata matches that gain a year (12 near, 8 by name, mostly China) are the same reservoir by name or place. The register's disagreements with Global Dam Watch are the GRanD years, which often date a raising or refurbishment: Buffelspoort 1937 in the register, 1979 in GRanD; Boskop 1959 against 1981. River and capacity agree on these (Buffelspoort, Sterkstroom, 10.33 against 10.3 million m³). Of the 196 GRanD years among the matches, 59 are within 2 years of the register. The register's wall heights are within 2 m of Global Dam Watch's on 79 of 111.

The register is limited by names: only 1,591 of the 23,056 dams inside South Africa have a name, so 4,578 rows find no dam. Years after 2016: 1 from the register.

A dam's year is taken from the first source that has one, in this order: an approved edit, a national register, Global Dam Watch, OpenStreetMap, Wikidata, then Global Surface Water. On 12 December 2026 the user chose to put the registers before Global Dam Watch, because a GRanD year often dates a raising rather than the first wall (Buffelspoort above).

The register's publications page also lists a Google Earth overlay of the Category 1–3 dams (January 2023). Its download answered "resource not found" to the user, and the site refuses automated requests. With positions, matching would no longer need a name, and many more of the 5,710 rows would find their dam.

National registers with positions match by place, not name. Against Global Dam Watch, within 1 km (`python dams/match.py register us`):

| | rows with a year | after 2016 | Global Dam Watch dams in the country (dated) | matched | years gained on them | agree (same, within 2) | rows with a year left for OpenStreetMap dams |
|---|---|---|---|---|---|---|---|
| United States | 73,605 of 92,545 | 454 | 4,862 (4,248) | 4,443 | 377 | 3,438 and 3,674 of 3,853 | 69,375 |
| Norway | 2,868 of 3,172 | 278 | 179 (121) | 152 | 43 | 86 and 99 of 106 | 2,719 |

The last column is an upper bound: how many find an OpenStreetMap dam is measured in the global build, since the sample holds only South Africa's seed blocks. On 14 December 2026 the user chose to add every national register we can reach. Not reached:

- **Spain**, MITECO's Inventario de Presas y Embalses: the download server reset the connection, and MITECO says on datos.gob.es that completion years are not yet published (planned for 2026).
- **India**, the Central Water Commission's National Register of Large Dams: `cwc.gov.in` answered HTTP 401.
- **Brazil**: reached, but without a build year (Sources above).

Card gaps filled (`data/dams/match/properties.json`):

| Property | Global Dam Watch has it | Wikidata fills, worldwide | Register fills, South Africa |
|---|---|---|---|
| name | 10,096 of 41,145 | 3,551 unnamed Global Dam Watch dams | |
| height | 9,311 | 712 | 657 matched dams, 61 more from the Wikipedia list |
| capacity | 35,334 | 4 | 656 |
| operator | none | 384 | |
| owner | none | 227 | owner group on 657 |
| river | 9,501 | 82 | 647 |
| main use / purpose | 8,435 | 427 | 650 |
| English Wikipedia article | | 3,620 | |

## Global Surface Water

Reading the yearly tiles in place over HTTP failed after 18 minutes: the JRC server dropped range requests (HTTP 502 and empty replies), and 2021 is not on it. `dams/gsw.py` now downloads each year's tile once with retries (about 13 MB a 10° tile) and takes 2021 from `gs://global-surface-water/downloads2021/yearly/`.

Kruger window, 409 reservoirs of 403 dams, 38 years (1984–2021) read with `python dams/gsw.py kruger`. The first year with water is the first year in which at least a quarter of the reservoir's cells are water, among years in which no more than half are missing. A reservoir that already holds water in its first valid year is stored as "before" that year (1984 or 1985).

| Reservoir size (30 m cells) | reservoirs | a first year | before 1985 | never a quarter water |
|---|---|---|---|---|
| under 10 (under 0.009 km²) | 116 | 2 | 0 | 114 |
| 10–99 | 204 | 48 | 31 | 125 |
| 100 and more | 89 | 48 | 30 | 11 |
| all | 409 | 98 | 61 | 250 |

Two first years are after 2016.

Check against the 33 dams in the window with a known year (register, else Global Dam Watch, else OpenStreetMap), taking each dam's largest reservoir:

- **Built in 1985 or later, 12 dams.** 8 within a year, 9 within 2, 2 off by 3–4 (gdw:24272 1997 against 1994, gdw:24273 1989 against 1985), and one small OpenStreetMap reservoir never reaches a quarter water.
- **Built before 1985, 21 dams.** 13 "before", or first water in 1984–1985, which is right (gdw:6695's first valid year is 1986). 4 get a first year 13–28 years late (gdw:24176 1973 against 1990, gdw:24177 1973 against 1986, gdw:29541 1971 against 1999, osm:w183207544 1968 against 1991): these lowveld reservoirs stood dry or low through the early years. 4 small OpenStreetMap reservoirs never reach a quarter water.

So the read dates a large reservoir well, and a year from it is a "first seen with water" year, never earlier than 1984. It leaves most small farm reservoirs without a year: 239 of the 320 under 100 cells. If it comes back, the rule should take the dam's largest reservoir and keep years after 1985 only when the reservoir is at least 100 cells, or show them as "first seen".

The download is the slow part. The window is one 10° tile a year, 489,833,922 bytes for 38 years (about 13 MB a tile). It took 2 hours 6 minutes, about 65 KB a second from the JRC server with retries; the counting took under a minute a year at a peak of 1.6 GB of memory.

A global read would need the about 350 tiles that hold dams for each of 38 years, about 13,000 tiles and 170 GB. At this rate that is about 700 tile-hours, so several days even with 8 downloads at once, if the JRC server allows it. Earth Engine holds the same data (`JRC/GSW1_4/YearlyHistory`) and could count the cells per reservoir without a download, but it needs a project with Earth Engine enabled. On 14 December 2026 the user deferred Global Surface Water: it would add 3 years after 2016 in the Kruger window, where the timeline would change, and the JRC download is slow. Costs for either route are in `cookbook/README.md`.

## What each source adds

Dams with a year, adding the sources in turn (a dam's largest reservoir for Global Surface Water):

| | South Africa blocks, 26,642 dams | Kruger window, 444 dams |
|---|---|---|
| Global Dam Watch and OpenStreetMap, before this parcel | 782 (2.9%), and 140 "built before" | 22 (5.0%), and 2 "built before" |
| + Wikidata | 823 | 25 |
| + Wikipedia list | 824 | 25 |
| + South Africa register | 1,148 (4.3%) | 39 (8.8%) |
| + Global Surface Water | not read | 166 (37%). It dates 156 dams, 127 of them new: 64 before 1986, 89 in 1986–2015, 3 in 2016–2021 |

An undated dam shows in every year of the 2016–2025 timeline, as a dam built before 2016 does. So on the map a year changes something only when it is after 2016, and Global Surface Water stops at 2021. Its pre-2016 years serve the card and later pressure trends.

## Table size

A `dams` row is kept for a dam with a name, a year or Global Dam Watch data: Kruger 134 of 444 (30%), Orange 57 of 490 (12%), Laos 56 of 1,858 (3%), South Africa blocks 3,132 of 26,642 (12%). The v3 archive holds about 1.56 million dam and reservoir shapes, or about 1.1 million dams at the South Africa ratio of 0.73 dams a shape. With every Global Dam Watch dam (41,145), the named OpenStreetMap dams (5% in the South Africa blocks) and the 3,551 Wikidata names, the table holds about 100,000 rows (60,000–200,000), about 50 MB with its indexes at about 0.5 KB a row. A row for every dam would be about 1.1 million rows, about 300 MB.

## Task 02: records, the `dams` table and the v4 tiles

The task file is `../naturewatch-app/docs/tasks/task-02-dam-records-tiles-v4.md`. The rules are in `cookbook/recipes/dam-records-v2.yaml`.

```
python dams/sources.py prepare --upload                 # the year sources as Parquet, and the countries, to seeds/dams/sources/
python dams/records.py kruger                           # one window's block records, on the laptop (no stream read
                                                        # unless data/water/basewater/<window>.parquet is there)
python dams/merge.py data/dams/records/kruger data/dams/records/orange --out data/dams/merged/windows
python dams/tiles.py kruger                             # a window's v4 archive from those, to data/dams/tiles/
python dams/render.py tiles data/dams/tiles/water-kruger.pmtiles --bbox 31.55 -25.55 31.95 -25.3 --zoom 10
python dams/batch.py submit records --pilot 30S_030E [--approved]
python dams/batch.py records --pilot                    # totals of the block records
python dams/batch.py merge --pilot                      # dams/merge.py on this computer, then uploads the merged files
python dams/batch.py submit tiles --pilot [--approved]
python dams/load.py counts|load|check [--pilot]         # DATABASE_URL (local stack by default) or SUPABASE_ACCESS_TOKEN
```

**Steps.**
- `records.py` runs per 10° block. It applies the task 01 rules (`model.py`, `barrier.py`, `match.py`) to the block's v3 dam rows, as `water/tiles.py` writes them. Before the stream test, it reads the Overture `base/water` stream and river lines that meet the block's wall-less OpenStreetMap reservoirs.
- `merge.py` joins the blocks:
  - A dam in two blocks becomes one.
  - Matches by position go to the nearest dam.
  - South Africa's register is matched by name inside South Africa.
  - The year order is applied, and each card value is taken from the first source that has it.
  - Natural Earth gives each dam its `iso3`.
- `tiles.py` writes the slim archive.
- `load.py` replaces the table's rows in one transaction. It connects through naturewatch-app's `supabase/import_wdpa.py`.

**Prepared sources** (`gs://nature-watch-bucket/seeds/dams/sources/`, 14 December 2026, 14,268,618 bytes):

| File | Rows | With a year | With a position |
|---|---|---|---|
| `wikidata.parquet` | 111,714 | 12,168 | 111,714 |
| `register_us.parquet` | 92,545 | 73,605 | 92,545 |
| `register_no.parquet` | 3,172 | 2,868 | 3,172 |
| `register_za.parquet` | 5,710 | 4,578 | 0 |
| `countries.parquet` | 258 Natural Earth 1:10m countries, version 5.1.1, public domain | | |

Five Wikidata items of task 01 have no readable coordinate and are left out.

**Windows on the laptop.** The block records give the task 01 counts:
- Kruger: 444 dams; 319 full, 2 partial, 17 offstream and 106 unknown; 28 Wikidata matches.
- Orange: 490 dams; 223 full, 2 partial, 10 offstream and 255 unknown; 4 Wikidata matches.

Their merge holds 934 dams and 194 table rows. Loaded into the local stack, it passed `check`: 81,920 bytes, `anon` reads and cannot write.

**Records pilot.** Approved with the task file: the six South Africa blocks of the task 01 sample in one task on spot `e2-standard-4`. Submitted on 14 December 2026 at 14:03 UTC as `dams-2026-10-records-pilot-30s-010e-and-5-202612141400`. It writes to `gs://nature-watch-bucket/scratch/dams/pilot/records/blocks/` and `gs://nature-watch-bucket/scratch/dams/pilot/blocks/`.

It failed in 9 s, before it read any data: `water/tiles.py` imports `tiles/pyramid.py`, which needs `pmtiles`, and the GDAL image has no `pmtiles`. Both jobs now run on the places Tippecanoe image. Resubmitted at 14:43 UTC as `dams-2026-10-records-pilot-30s-010e-and-5-202612141443`.

```
gcloud batch jobs describe dams-2026-10-records-pilot-30s-010e-and-5-202612141443 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete dams-2026-10-records-pilot-30s-010e-and-5-202612141443 --location=europe-west1 --project=nature-watch-387210   # cancel
```

The second run SUCCEEDED in 85 s; the blocks took 68 s, 9 of them fetching seeds, at a peak of 1.36 GB. It read 259,021 stream and river lines. Against the task 01 sample of the same blocks (Dam id, Barrier, Years and properties, Table size above):

| | Task 01 sample | Pilot |
|---|---|---|
| dams | 26,642 | 26,644 after the merge (26,646 block rows; 2 dams in two blocks) |
| full, partial, offstream, unknown | 8,690, 27, 583, 17,342 (no stream lines read) | 10,281, 27, 583, 15,753: 1,591 wall-less reservoirs meet a stream or river |
| Wikidata matches | 348 | 348 |
| South Africa register matches | 657 | 662, now with Global Dam Watch names too; 475 ambiguous |
| table rows | 3,132 | 3,141 (58,511 bytes of Parquet) |
| dated | 1,148 | 1,145, and 133 "built before" |
| points by last zoom 9–13 | 3,369; 5,759; 11,097; 2,637; 3,780 | 3,369; 5,759; 11,097; 2,637; 3,782 |

Years by source in the pilot: the South Africa register 617, Global Dam Watch 495, OpenStreetMap 17 and Wikidata 16. Three are after 2016. The merged files are in `gs://nature-watch-bucket/scratch/dams/pilot/records/`. In the local stack, `load` wrote the 3,141 rows in 0.2 s and `check` passed: 1,032,192 bytes, `anon` reads and cannot write.

**Tiles pilot.** A first submission, `dams-2026-10-tiles-pilot-202612141513`, planned 0 blocks: the plan read the full run's records instead of the pilot's. It was deleted before it ran, and the plan was fixed. Resubmitted as `dams-2026-10-tiles-pilot-202612141515`: 1 task, the 6 pilot blocks, spot `e2-standard-8`. It writes `gs://nature-watch-bucket/scratch/dams/pilot/water.pmtiles`.

```
gcloud batch jobs describe dams-2026-10-tiles-pilot-202612141515 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete dams-2026-10-tiles-pilot-202612141515 --location=europe-west1 --project=nature-watch-387210   # cancel
```

It failed in 13 s: `import tiles` in the job found the repo's `tiles/` folder, not `dams/tiles.py`. `dams/batch.py` now loads the file by its path. Resubmitted as `dams-2026-10-tiles-pilot-202612141653`.

```
gcloud batch jobs describe dams-2026-10-tiles-pilot-202612141653 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete dams-2026-10-tiles-pilot-202612141653 --location=europe-west1 --project=nature-watch-387210   # cancel
```

It succeeded: 31 s on the machine, 16:57 UTC. 16,047,241 bytes, zooms 2–13. Features: 35,907 in `dams` (26,644 points and the walls from zoom 10), 25,115 reservoirs, 26,518 works. The feature read took 6.5 s, Tippecanoe 9.5 s, peak 0.34 GB. The largest tile is 126,256 bytes at zoom 8 and under 5 KB at zoom 13. Kruger renders from the archive are `data/dams/renders/tiles-water-z7.png`, `-z10.png` and `-z13.png`: the undated dams are blue and the dated ones orange.

**Records, all blocks.** Approved by the user on 15 December 2026 with the revised cost. Submitted at 07:41 UTC as `dams-2026-10-records-202612150739`: 20 tasks, 342 blocks (5–23 a task), spot `e2-standard-4`. It writes `gs://nature-watch-bucket/seeds/dams/records/2026-10/v1/blocks/` and the block shapes to `gs://nature-watch-bucket/scratch/dams/blocks/`.

```
gcloud batch jobs describe dams-2026-10-records-202612150739 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete dams-2026-10-records-202612150739 --location=europe-west1 --project=nature-watch-387210   # cancel
```

**Hosted table.** `supabase db push --linked` applied `20261214120000_dams.sql` on 15 December 2026 after a dry run that listed only it. The hosted `dams` table is empty, with its five sources; anon can read it and cannot insert.

The records job succeeded: 20 tasks in 21 min 32 s, 2.07 task-hours of block work and fetch, peak 5.3 GB. The slowest block, `50N_020E`, took 493 s. It read 24,715,932 streams; 99,602 dams have a wall that crosses one.

**Merge, all blocks.** `python dams/batch.py merge` on the laptop: 39 minutes, 163 s of it the merge and the rest the block downloads, one file at a time. 290 of the 342 blocks hold dams.

| | All blocks |
| --- | --- |
| Dams | 1,340,798 (80 in two or more blocks) |
| Rows for the table | 257,249, 5,712,555 bytes |
| Barrier full / partial / offstream / unknown | 363,292 / 2,038 / 9,379 / 966,089 |
| Dams with `since` / `before_year` | 67,327 / 2,369 |
| `since` by source | US 48,937, Global Dam Watch 10,966, Wikidata 4,122, Norway 1,574, OpenStreetMap 1,111, South Africa 617 |
| `since` after 2016 | 484 |
| Points by last zoom 9 / 10 / 11 / 12 / 13 | 134,315 / 157,267 / 275,252 / 257,388 / 516,576 |

**Hosted load, 15 December 2026.** `dams/load.py load` put 257,249 rows in the hosted table in 78 s. `check` passed: the rows, years by source and barrier classes match the file, the table is 49,332,224 bytes, anon reads a row with its source title and cannot insert. The estimate was about 130,000 rows and 40–60 MB.

**Tiles, all blocks.** Submitted at 08:55 UTC as `dams-2026-10-tiles-202612150853`: 1 task, 342 blocks, spot `e2-standard-8`. It writes `gs://nature-watch-tiles/water/2026-10/v4/water.pmtiles`.

```
gcloud batch jobs describe dams-2026-10-tiles-202612150853 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete dams-2026-10-tiles-202612150853 --location=europe-west1 --project=nature-watch-387210   # cancel
```

It succeeded: 16 min 44 s, 868,254,955 bytes, zooms 2–13, peak 1.3 GB. The feature read took 295 s and Tippecanoe 669 s. Features: 1,612,599 in `dams` (1,340,798 points and the walls), 1,242,558 reservoirs, 2,463,058 works. The public Range request returns 206 with the immutable cache header.

**Zoom 7 is incomplete.** The largest zoom 7 tile reached 497,037 bytes, and `--drop-densest-as-needed` dropped dots across the whole zoom to stay under 500 KB. The pilot was too small to show it. Distinct dams with a point, counted with `tippecanoe-decode`:

| Zoom | Dams with a point | Expected | Global Dam Watch dams among them |
| --- | --- | --- | --- |
| 6 | 41,145 | 41,145 | 41,145 |
| 7 | 730,863 | 1,340,798 | 35,436 of 41,145 |
| 8 | 1,340,798 | 1,340,798 | 41,145 |

In the Kruger tile, zoom 7 also lost 20 of 481 reservoirs and 56 of 839 works lines; zooms 8–13 match the pilot. The densest zoom 7 tile (72/40) would hold 60,803 dots.

The archive's `strategies` metadata confirms that zoom 7 is the only zoom that dropped features: 1,428,519 of them, from a tile that would have been 828,854 bytes.

**Tiles v5.** The user approved a rebuild with the small OpenStreetMap dots from zoom 8 (`osm_dot_min_zoom`), and deleting v4 once v5 passes. It has a new path because v4 is served with a one-year cache. Submitted at 13:20 UTC on 15 December 2026 as `dams-2026-10-tiles-202612151318`: 1 task, 342 blocks, spot `e2-standard-8`. It writes `gs://nature-watch-tiles/water/2026-10/v5/water.pmtiles`.

```
gcloud batch jobs describe dams-2026-10-tiles-202612151318 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete dams-2026-10-tiles-202612151318 --location=europe-west1 --project=nature-watch-387210   # cancel
```

It succeeded: 17 min 38 s, 859,020,710 bytes, zooms 2–13, the same feature counts as v4, peak 1.3 GB. `strategies` shows no dropped features at any zoom, and the largest zoom 7 tile is 136,167 bytes. Distinct dams with a point: 41,145 at zoom 6, 41,145 at zoom 7 (every Global Dam Watch dam) and 1,340,798 at zoom 8. The Kruger renders `tiles-water-v5-z10.png` and `-z13.png` are identical to v4's; zoom 7 shows the Global Dam Watch dots and the reservoirs. The Range check passed.

On 15 December 2026 v4 and `gs://nature-watch-bucket/scratch/dams/` were deleted, and no Batch job was left running. The scratch held the block shapes, so a later tiles build must first run the records job again (about $0.15).

## Task 03b: record fixes

The rules are in `dams/merge.py` (`choose_registers`, `choose_items`, `tidy`) and `dams/match.py`. The block job now writes every register dam within 1 km of a dam, with its distance to the nearest wall, and the merge chooses. The values checked by hand are now approved edits (Task 04 below). `dams/load.py compare` sets a file's values against Global Dam Watch, and `load` refuses a file where over 1% of a source's heights (3 times apart) or capacities (10 times apart) disagree.

**Pilot, 16 December 2026.** `dams-2026-10-records-pilot-30n-100w-and-26-202612160752`: the 27 blocks of the contiguous United States, Norway and South Africa, 1 task, spot `e2-standard-4`, 29 min 36 s.

| Dams that disagree with Global Dam Watch | Records v1 | Pilot |
| --- | --- | --- |
| US heights, 3 times apart | 114 of 3,882 | 3 of 3,822 |
| US capacities, 10 times apart | 169 of 3,965 | 26 of 3,897 |
| South Africa capacities | 18 of 327 | 0 of 311 |
| Norway capacities | 12 of 142 | 1 of 135 |
| US years, over 10 years apart | 159 of 3,897 | 101 of 3,837 |
| South Africa years | 115 of 242 | 113 of 233 |

v1 is the whole world and the pilot its 27 blocks, which hold nearly all the dams of these registers. Heights and capacities are also what the rules judge by, so the years are the independent check. Most of the years still apart are a first construction against a later raising or rebuilding, such as Fort Peck (1940 against 1957).

Against v1 in the same blocks, 49,335 years are the same, 677 changed, 2,696 were lost and 7,499 gained. A pond and its wall that do not touch are two dams here, and both now take the register dam whose name they share.

**Names.** With OpenStreetMap's name first, 2,907 of 7,828 Global Dam Watch dams named in both would get a different name: 1,448 in another script, and many parts of a dam (Mica: Spillway Sluice Gates). In South Africa 36 would change, mostly to the current name.

**Records v2, all blocks.** Approved by the user on 16 December 2026, with OpenStreetMap's name first in South Africa only. Submitted as `dams-2026-10-records-202612160839`: 20 tasks, 342 blocks, spot `e2-standard-4`. It writes `gs://nature-watch-bucket/seeds/dams/records/2026-10/v2/blocks/`, with the shapes. `20261216120000_checked_dam_years.sql` was applied to the hosted database after a dry run.

```
gcloud batch jobs describe dams-2026-10-records-202612160839 --location=europe-west1 --project=nature-watch-387210
gcloud batch jobs delete dams-2026-10-records-202612160839 --location=europe-west1 --project=nature-watch-387210   # cancel
```

It succeeded in 18 min 37 s. The merge (`merge`, 5 min 24 s on the laptop, with one download call for every block) gave the same 1,340,798 dams and 254,850 rows. 72,008 dams have `since`, against 67,327: US 53,871, Global Dam Watch 10,999, Wikidata 3,926, Norway 1,483, OpenStreetMap 1,109, South Africa 598 and 22 checked by hand. 479 are after 2016. Every source passes `compare`: US heights 3 of 3,858 and capacities 26 of 3,935, South Africa 0, Norway 1 of 135.

**Hosted load.** 254,850 rows in 75 s, and `check` passed. The table reads 98,910,208 bytes until the space of the replaced rows is used again; v1 alone was 49 MB.

**Tiles v6.** `dams-2026-10-tiles-202612160910`, one spot `e2-standard-8`, 16 min 58 s, 859,051,528 bytes at `gs://nature-watch-tiles/water/2026-10/v6/water.pmtiles`. No zoom dropped a feature. 41,145 dams have a point at zooms 6 and 7, and 1,340,798 at zoom 8. v5 stays until no deployed app reads it. The scratch was deleted; the block shapes are with the records, so a later tiles build needs only the merge and the tiles job.

## Task 04: approved dam edits

Admins set a dam's year or barrier in the app (`dam_edits`, naturewatch-app `docs/database/design.md` §4.8). `dams/batch.py merge` reads the approved edits, read-only, into `edits.csv` beside the merged records, and `dams/merge.py` puts them before every source (`dams/edits.py`). The file holds no notes or people. Run the merge and the load with `SUPABASE_ACCESS_TOKEN`, as without it both read the local stack.

`dams/load.py load` stops when the approved edits are no longer those of the file, or when an edited dam is not in the records. Run the merge again, then the tiles job, which reads the same index.

**Check, 16 December 2026.** The merge of the v2 blocks on the laptop (165 s, nothing uploaded) with the 23 first edits gives v2's 254,850 rows and 1,340,798 index rows. Every index row is the same. In the table rows, 98 dams have another name that differs only in its capitals: the merge used to keep either spelling at random, and now keeps the same one on every run.
