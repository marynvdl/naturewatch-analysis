# Pipelines

> 💡 How a dataset becomes published objects

This repository publishes data. The web app, `naturewatch-app`, reads the published objects.

## Where a document lives

The same table belongs in the app blueprint.

| Subject                                                                         | Source of truth                                                                                                                                                                       |
| ------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| How to read the published map                                                   | [naturewatch-app](https://github.com/marynvdl/naturewatch-app/blob/develop/docs/using-the-map.md) `docs/using-the-map.md`                                                             |
| What each map layer shows, and its limits                                       | [naturewatch-app](https://github.com/marynvdl/naturewatch-app/blob/develop/docs/data.md) `docs/data.md`                                                                               |
| The running system and the published contract: buckets, object paths, catalogue | [naturewatch-app](https://github.com/marynvdl/naturewatch-app/blob/develop/docs/blueprint.md) `docs/blueprint.md`                                                                     |
| Dated inspection notes                                                          | [naturewatch-app](https://github.com/marynvdl/naturewatch-app/blob/develop/docs/blueprint-notes.md) `docs/blueprint-notes.md`                                                         |
| The first Sooty Earth release plan                                              | [naturewatch-app](https://github.com/marynvdl/naturewatch-app/blob/develop/docs/sooty-earth-roadmap.md) `docs/sooty-earth-roadmap.md`                                                 |
| How a dataset becomes published objects                                         | This file                                                                                                                                                                             |
| The hand-edited layer catalog                                                   | [`cookbook/recipes/`](../cookbook/recipes/)                                                                                                                                           |
| How to run a step, and what that run cost                                       | The step README: [`cookbook/README.md`](../cookbook/README.md), [`seed/README.md`](../seed/README.md), [`sprout/README.md`](../sprout/README.md), [`gee/README.md`](../gee/README.md), [`places/README.md`](../places/README.md) |

## Data path

```mermaid
flowchart TD
  external[External data]
  recipe[Cookbook recipe]
  seed[Seed]
  bucket[(nature-watch-bucket)]
  sprout[Sprout]
  stats[Stats]
  tiles[Tiles]
  places[Places]
  tilesBucket[(nature-watch-tiles)]
  database[(App database)]
  app[Web app]

  external --> seed
  recipe --> seed
  recipe --> sprout
  recipe --> stats
  recipe --> tiles
  recipe --> places
  seed -->|writes the seed| bucket
  bucket -->|reads the seed| sprout
  sprout -->|writes the sprout raster| bucket
  bucket -->|reads the sprout raster| stats
  bucket -->|reads the sprout raster| tiles
  database -->|reads current boundaries| stats
  stats -->|writes place_stats| database
  database -->|reads boundaries and stats| places
  tiles -->|writes map tiles| tilesBucket
  places -->|writes PMTiles| tilesBucket
  tilesBucket --> app
  database --> app
```

The web app and the database belong to `naturewatch-app`. The arrows into them are the handoff. How the browser reaches those stores is documented there.

There is no pipeline orchestrator in this release. Each job is started by hand. A later global year can add one, as its own decision.

## Pieces

| Piece       | What it does                                                                                                                                                                                              | Now                                                                                                                                                  |
| ----------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| Cookbook    | The only catalog edited by hand. A YAML recipe names a raster year or a places archive.                                                                                                                   | `cookbook/recipes/cropland-2024.yaml` is the South Africa GLAD cropland 2024 run. `cookbook/recipes/cropland-2024-v2.yaml` names 223 global tiles and the version 2 paths. `cookbook/recipes/cropland-2024-v3.yaml` is the version 3 share tiles over the same seed and sprout. `cookbook/recipes/places-protected-areas.yaml` is the protected-area archive. `cookbook/recipes/buildings-2023-v1.yaml` is Buildings 2023: Google Temporal 2023 where Google has data, otherwise TEMPO 2023 Q4. Its seeds (task 02) and sprout (task 03) are written; its tiles are not. The comparison scripts are in [`buildings/`](../buildings/README.md). `cookbook/recipes/roads-2026-10-v1.yaml` is Roads from Overture release `2026-10-21.0`: a seed, a sprout on the stats grid and raster PMTiles. Its seed and sprout are written (task 02), and its tiles (task 03). The scripts are in [`roads/`](../roads/README.md). `cookbook/recipes/power-lines-2026-10-v1.yaml` and `power-sites-2026-10-v1.yaml` are the Energy layer from the same release: one seed of every `base/infrastructure` subtype, two sprouts, raster tiles for lines and vector tiles for sites. Its seed and sprouts are written (task 02), and its tiles (task 03). The scripts are in [`energy/`](../energy/README.md). `cookbook/recipes/dams-2026-10-v1.yaml` and `water-works-2026-10-v1.yaml` are the Water layer: Global Dam Watch v1.0 and OpenStreetMap dams and reservoirs, and OpenStreetMap water works, from the Energy seed and a new seed of Overture `base/water`, two sprouts and one vector archive. Sampled in task 01. Its seeds and sprouts are written (task 02), and its tiles (task 03). `cookbook/recipes/dams-2026-10-v2.yaml` (task 03b) also treats as reservoirs the water polygons, ponds and lakes of at most 10 km² that an OpenStreetMap dam touches, or those of any size named as reservoirs. It also draws each Global Dam Watch card once. The scripts are in [`water/`](../water/README.md). |
| Seed        | Brings in the publisher’s files, checks them against the recipe, and writes a clip under the seed path.                                                                                                   | The six South Africa tiles and the mainland clip are in `gs://nature-watch-bucket/seeds/cropland/glad/2024/v1/`. The global seed holds 223 checked tiles, 5,289,882,209 bytes, at flat file names under `seeds/cropland/glad/2024/v2/`. Check job `seed-cropland-glad-2024-v2` succeeded and moved those tiles off the host path. Later checks leave the host path in place. The run record is [`seed/README.md`](../seed/README.md). Roads: `gs://nature-watch-bucket/seeds/roads/overture/2026-10-21.0/`, GeoParquet by 10° block, 307,681,940 rows in 363 blocks, 41,171,304,479 bytes, written by Batch job `roads-2026-10-v1-seed-202611180633` on 18 November 2026. The run record is [`roads/README.md`](../roads/README.md). Energy: `gs://nature-watch-bucket/seeds/infrastructure/overture/2026-10-21.0/`, every `base/infrastructure` subtype as GeoParquet by 10° block, 158,979,260 rows in 392 blocks, 11,619,756,637 bytes, written by Batch job `energy-2026-10-seed-202611280952` on 28 November 2026. The run record is [`energy/README.md`](../energy/README.md). Water: `gs://nature-watch-bucket/seeds/water/overture/2026-10-21.0/`, the Overture `base/water` reservoirs, basins, canals and wastewater as GeoParquet by 10° block, 2,102,557 rows in 295 blocks, 1,078,986,275 bytes, written by Batch job `water-2026-10-seed-202612030655` (and the `10N_100E` pilot) on 3 December 2026; and `gs://nature-watch-bucket/seeds/dams/gdw/1.0/`, Global Dam Watch v1.0 dams and reservoirs as two GeoParquet files, 78,461,185 bytes, written on the laptop. Version 2 (task 03b): `gs://nature-watch-bucket/seeds/water/overture/2026-10-21.0/v2/`, the v1 rows plus 82,665 water polygons, ponds and lakes that an OpenStreetMap dam touches, 2,185,222 rows in 302 blocks, 1,300,661,484 bytes. It was written by Batch job `water-2026-10-seed-202612031202` and the `30S_030E` pilot on 3 December 2026. Version 3 (task 03c): `gs://nature-watch-bucket/seeds/water/overture/2026-10-21.0/v3/`, the v2 rows plus the water polygons, ponds and lakes named as a dam, reservoir or pond, 2,238,589 rows in 302 blocks, and `natural-lakes.parquet`, the 148 Global Dam Watch reservoirs drawn as lakes, 1,332,509,019 bytes in all. It was written by Batch job `water-2026-10-seed-202612040905` and the `30S_030E` pilot on 4 December 2026, and the lakes file on the laptop. The run record is [`water/README.md`](../water/README.md). |
| Data store  | Private bucket `nature-watch-bucket`, project `nature-watch-387210`, region EU. Sprout rasters and the static STAC files for that version live here.                                                       | Public access prevention is on. Fire COGs stay at `COGS/fire/<year>/`.                                                                               |
| Sprout      | Writes one versioned raster later steps read. Class values, nodata, and CRS are in the file. Static STAC files are generated from the recipe into the same version folder. They are not a second catalog. | `gs://nature-watch-bucket/sprouts/cropland/2024/v1/cropland-2024-zaf.tif` and the STAC files beside it. Written by a hand-started Batch job in `europe-west1`. Version 2 is not written. The single global COG job failed twice, on a dataset pool limit and then on the 12 hour limit, and was cancelled. The next run is per tile. The run record is [`sprout/README.md`](../sprout/README.md). Roads: `gs://nature-watch-bucket/sprouts/roads/2026-10/v1/`, two bands `level` and `surface`, one COG per 10° block under `blocks/` (367 blocks, 4,892,927,438 bytes), `roads-2026-10.vrt` with no nodata, and the STAC files `collection.json` and `roads-2026-10-v1.json`. Written by Batch job `roads-2026-10-v1-sprout-202611180725` on 18 November 2026. Not registered in `sprouts`. The run record is [`roads/README.md`](../roads/README.md). Buildings: `gs://nature-watch-bucket/sprouts/buildings/2023/v1/`, two bands `share` (value ÷ 250, nodata 255) and `source` (0 none, 1 Google, 2 TEMPO), one COG per 10° block under `blocks/` (363 of 488 blocks, 8,298,520,056 bytes), `buildings-2023.vrt`, and the STAC files `collection.json` and `buildings-2023-v1.json`. Written by Batch job `sprout-buildings-2023-v1-202611181407` on 18 November 2026. Not registered in `sprouts`. The run record is in [`sprout/README.md`](../sprout/README.md). Energy: `gs://nature-watch-bucket/sprouts/power-lines/2026-10/v1/` (band `voltage`, 266 blocks, 794,346,803 bytes) and `gs://nature-watch-bucket/sprouts/power-sites/2026-10/v1/` (band `source`, 298 blocks, 551,995,696 bytes), one COG per 10° block under `blocks/`, `power-lines-2026-10.vrt` and `power-sites-2026-10.vrt` with no nodata, and their STAC files. Written by Batch job `energy-2026-10-sprout-202611281042` on 28 November 2026. Not registered in `sprouts`. The run record is [`energy/README.md`](../energy/README.md). Water: `gs://nature-watch-bucket/sprouts/dams/2026-10/v1/` (band `kind`, 287 blocks, 569,012,249 bytes) and `gs://nature-watch-bucket/sprouts/water-works/2026-10/v1/` (band `kind`, 278 blocks, 558,871,598 bytes), one COG per 10° block under `blocks/`, `dams-2026-10.vrt` and `water-works-2026-10.vrt` with no nodata, and their STAC files. Written by Batch job `water-2026-10-sprout-202612030710` on 3 December 2026. `gs://nature-watch-bucket/sprouts/dams/2026-10/v2/` (task 03b) holds the `kind` band again, with the touched reservoirs, in 289 blocks and 576,140,627 bytes, with its VRT and STAC files. It was written by Batch job `water-2026-10-sprout-202612031722` on 3 December 2026. `gs://nature-watch-bucket/sprouts/dams/2026-10/v3/` (task 03c) adds the named reservoirs and draws the natural lakes as lakes, in 289 blocks and 574,869,871 bytes, with its VRT and STAC files. It was written by Batch job `water-2026-10-sprout-202612041321` on 4 December 2026. `water-works` has only version 1. Not registered in `sprouts`. The run record is [`water/README.md`](../water/README.md). |
| Stats       | Counts the sprout raster inside each place's current boundary and writes square kilometres, percent, and valid coverage to the app database as `place_stats` rows of one `stat_runs` row. The formula is `area-weighted-spheroid-v1`. Paused until a later parcel resumes it. | The 941 South Africa results of 22 October 2026 are 2,823 `place_stats` rows for sprout `cropland-2024-v1` (app task 07 copied them from `facts`). The run record is [`stats/README.md`](../stats/README.md). |
| Tiles       | Builds map tiles from the sprout raster and writes them to public `nature-watch-tiles`. Colour is applied in the client.                                                                                  | Cropland zooms 0–12 are at `gs://nature-watch-tiles/cropland/2024/v1/`. Written by Batch job `tiles-cropland-2024-v1`. The run record is [`tiles/README.md`](../tiles/README.md). Fire stays on `tasks/fireTiles`. Version 2: `gs://nature-watch-tiles/cropland/2024/v2/cropland.pmtiles`, zooms 0–12, 5,084,649 tiles, 2,814,675,979 bytes, `q3`. Version 3 (task 09b): `gs://nature-watch-tiles/cropland/2024/v3/cropland.pmtiles`, 512 px share tiles, zooms 0–11, 1,275,734 tiles, 3,462,749,057 bytes. The app still reads v2 until task 10. The run record is in `tiles/README.md`. Roads (task 03): `gs://nature-watch-tiles/roads/2026-10/v1/roads.pmtiles`, 512 px palette tiles, zooms 0–11, 617,574 tiles, 4,734,899,752 bytes, built from the roads sprout in 694 shards by Batch jobs `roads-2026-10-v1-tiles-202611181112` and `roads-2026-10-v1-merge-202611181311` on 18 November 2026. The run record is [`roads/README.md`](../roads/README.md). Buildings (task 05): `gs://nature-watch-tiles/buildings/2023/v1/buildings.pmtiles`, 512 px share palette tiles, zooms 0–12, 1,520,020 tiles, 9,893,205,483 bytes, built from the buildings sprout in 557 shards by Batch jobs `buildings-2023-v1-tiles-202611201335` and `buildings-2023-v1-merge-202611202010` on 20 November 2026, with the settings of the task 04 sample. The run record is [`buildings/README.md`](../buildings/README.md). Energy (task 03): `gs://nature-watch-tiles/energy/2026-10/v1/power-lines.pmtiles`, 512 px palette tiles, zooms 0–11, 303,145 tiles, 625,487,469 bytes, built from the power-lines sprout in 471 shards by Batch jobs `energy-2026-10-tiles-202611301323` and `-202611301444` and `energy-2026-10-merge-202611301715`; and `gs://nature-watch-tiles/energy/2026-10/v1/power-sites.pmtiles`, one Tippecanoe layer `sites`, zooms 2–14, 2,180,922 features from the seed, 457,136,683 bytes, by Batch job `energy-2026-10-sites-202611301445` on the places Tippecanoe image. Both on 30 November 2026. The run record is [`energy/README.md`](../energy/README.md). Water (task 03): `gs://nature-watch-tiles/water/2026-10/v1/water.pmtiles`, one Tippecanoe archive with the layers `dams`, `reservoirs` and `works`, zooms 2–13, 5,288,195 features from the water, Energy and Global Dam Watch seeds, 706,501,497 bytes, by Batch job `water-2026-10-tiles-202612030859` on the places Tippecanoe image on 3 December 2026. Version 2 (task 03b): `gs://nature-watch-tiles/water/2026-10/v2/water.pmtiles`, the same layers and zooms from the v2 seed and `dams` v2, 5,406,330 features, 739,823,479 bytes, by Batch job `water-2026-10-tiles-202612031759` on 3 December 2026. Version 3 (task 03c): `gs://nature-watch-tiles/water/2026-10/v3/water.pmtiles`, from the v3 seed and `dams` v3, with borrowed names, 5,511,651 features, 748,105,123 bytes, by Batch job `water-2026-10-tiles-202612041438` on 4 December 2026. The run record is [`water/README.md`](../water/README.md). |
| Places      | Reads the current boundaries of published places of one type, and their preferred cropland percent, from the app database and writes one PMTiles archive to public `nature-watch-tiles`. Colour is applied in the client. Later place types can add another recipe.     | Protected areas are `gs://nature-watch-tiles/places/protected-areas/v1/places.pmtiles`, and recognitions `gs://nature-watch-tiles/places/recognitions/v1/recognitions.pmtiles`. Both were built with Tippecanoe on 12 November 2026, as Batch jobs `places-places-protected-areas-20261112180636` (39,457 conservation areas, 491,711,008 bytes) and `places-places-recognitions-20261112180655` (11,480 recognitions, 211,821,181 bytes), zoom 0 to 12, succeeded. The run record is [`places/README.md`](../places/README.md). |
| Tiles store | Public bucket `nature-watch-tiles`.                                                                                                                                                                       | Cropland version 1 is `cropland/<year>/v<n>/{z}/{x}/{y}.png`. Version 2 is `cropland/2024/v2/cropland.pmtiles`, written 2 November 2026. Version 3 is `cropland/2024/v3/cropland.pmtiles`, written 8 November 2026. Roads is `roads/<Overture year-month>/v<n>/roads.pmtiles`. Buildings is `buildings/<year>/v<n>/buildings.pmtiles`. Energy is `energy/<Overture year-month>/v<n>/power-lines.pmtiles` and `power-sites.pmtiles`. Water is `water/<Overture year-month>/v<n>/water.pmtiles`. Fire tiles are `fire/<year>/{z}/{x}/{y}.png`. Places archives are `places/<type>/v<n>/places.pmtiles`. The 2015 and 2019 crop tiles stay at `crop/`. |

The crop, built, and bare virtual-machine tasks are retired. Their folders and workflow files are in `archive/vm-tile-tasks/`. Those workflows are not in `.github/workflows/`, and they do not start a machine. The dams Mapbox recipe is in `archive/mapbox-dams/`. The map still reads the existing tileset.

## Direction for the sprout step

Decided on 30 October 2026, not built. A later year writes one Sprout COG per geographic tile, with full-resolution classes only and no maximum or `q3` overviews. The Tiles step owns resampling, and Stats and Tiles read the collection of tiles, for example through a VRT. Each tile is resumable. Compression is benchmarked first. The reasons and open questions are in [`sprout/README.md`](../sprout/README.md). The version 2 global COG is written as one file this year.

## Fetch

The South Africa seed was fetched on a laptop. `seed/cropland.py` downloaded the GLAD tiles in small ranges, because that server closes long connections, checked them, cut the clip, and uploaded the result.

A later global year fetches with a Storage Transfer Service job in project `nature-watch-387210`. The job is started by hand and is not on a schedule. Its source is a URL list built from the recipe. Its destination is that recipe’s seed path. Google writes the objects into the bucket. The laptop is not on the path.

The transfer does not check pixels. Storage Transfer writes each object as the source host plus the URL path, under the recipe seed path. The GDAL job next to the bucket then checks the grid and the class values and leaves that path in place. A listed tile that fails stops that job. The 2024 check job `seed-cropland-glad-2024-v2` moved each tile that passed to the file name. The global recipe has no clip. The South Africa clip was written on the laptop. Both jobs are started by hand.

## Fire, as it runs today

```mermaid
flowchart LR
  firms[NASA FIRMS]
  export[Earth Engine export]
  cogs[nature-watch-bucket]
  build[Fire tiles on a GitHub runner]
  tiles[nature-watch-tiles]
  map[Catalogue and map]

  firms --> export --> cogs --> build --> tiles --> map
```

`gee/fire/export_fire.py` writes one COG per Africa block to `gs://nature-watch-bucket/COGS/fire/<year>/`. The tile workflow reads those COGs and writes `gs://nature-watch-tiles/fire/<year>/`. Adding the year to the map is a change in the app catalogue.

## Keeping this page current

Change the diagram when the path changes. Change the status table when a step starts or finishes. Leave the cost of a run in that step’s README. When a new object is one the app or the stats step will read, also update `docs/blueprint.md` in `naturewatch-app` in that same piece of work.
