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

**Sprout.** One `uint8` band `status` on the stats grid, EPSG:4326 at 0.00025°. Each kept segment is cut into parts by its flags (`rules.pieces`, with Shapely's `substring` on the fraction of the line), and the parts are burned all-touched in ascending status, so the highest wins. No nodata.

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
