# JOB1/data: tiles, building footprints and addresses for the GTA LiDAR extent

Built 2026-12-27 from Overture Maps release 2026-12-16.0 (buildings, addresses, divisions) and the NRCan LiDAR tile listing (`data-trial/tiles.json`).
Extent: UTM 17N E 566-663 km, N 4791-4879 km. All coordinates are NAD83(CSRS) / UTM zone 17N (EPSG:2958), metres.
Scripts that made everything: `JOB1/prep/` (`tiles.py`, `fetch.py`, `build.py`, `match.py`, `readme.py`); numbers below come from `JOB1/prep/stats.json`.

## Loading one tile (about 10 ms warm, 0.2-0.4 s for the first call in a process)

```python
import sys; sys.path.insert(0, "roof-pipeline/data")
from load import buildings_for_tile, addresses_for_tile, tile_urls, todo, buildings_table, addresses_table, addresses_for_bids
for bid, poly, n_addr in buildings_for_tile("E6310_N48400"): ...   # shapely Polygon, EPSG:2958
addresses_for_tile("E6310_N48400")       # list of dicts
tile_urls("E6310_N48400")                # COPC URLs of the core flights over the tile, oldest first (extra=True adds GTA_2023 etc.)
todo()                                   # tiles in processing order
```
`buildings.parquet` and `addresses.parquet` are sorted by `tile` with small row groups (4,096 and 16,384 rows), so a tile is one or two row groups.
Without `load.py`: `pq.read_table("buildings.parquet", filters=[("tile","==","E6310_N48400")])`.
A building belongs to the tile holding its centroid. `edge=True` (44,626 buildings) means the outline crosses the tile border: the roof needs points from the neighbouring tile too.
Files are replaced atomically (temp name then rename); `load.py` notices a replaced file.

## Files and row counts

| file | rows | size | what |
|---|---|---|---|
| `tiles.parquet` | 12,915 | 0.2 MB | one row per LiDAR file: 7,304 files of the 5 core projects (4,653 distinct 1 km tiles) plus 5,611 files of 6 extra projects inside the extent |
| `buildings.parquet` | 1,156,622 | 207 MB | every Overture building with its centroid in the extent |
| `addresses.parquet` | 2,482,165 | 112 MB | every Overture address point in the extent (1,331,719 distinct civic addresses on 31,743 street+city keys; 47.9% of rows are units of a civic address) |
| `tiles_todo.parquet` | 1,939 | 58 kB | tiles with core LiDAR and at least 20 addressed buildings, in processing order |
| `tiles_todo_extra.parquet` | 169 | 14 kB | same, for tiles that only an extra project covers |

### tiles.parquet
`project`, `core` (true for the five projects of `tiles.json`: GTA2014, GTA2015, PEEL, York_2019, HALTON; false for the extra projects, see "Extra LiDAR projects"), `provider` (bucket folder: NRCAN, TRCA, ON), `tile` ("E6310_N48400" = south-west corner, units of 100 m), `e_km`, `n_km` (south-west corner in km), `url`, `size_bytes`, `flight_date` (YYYYMMDD from the file name; Lake_Simcoe_2019 only gives the year).

| project | core | files | GB | flight dates |
|---|---|---|---|---|
| GTA2014 | yes | 1,293 | 88.7 | 20140420 to 20140506 |
| GTA2015 | yes | 1,555 | 100.1 | 20150403 to 20150425 |
| PEEL | yes | 567 | 81.6 | 20160505 to 20160506 |
| HALTON | yes | 1,148 | 143.8 | 20180319 to 20180509 |
| York_2019 | yes | 2,741 | 322.6 | 20190809 to 20190918 |
| BRAMPTON | no | 96 | 10.3 | 20151108 |
| MILTON | no | 211 | 29.8 | 20171124 to 20180509 |
| Whitby | no | 2 | 0.1 | 20180621 |
| Lake_Simcoe_2019 | no | 376 | 42.2 | 2019 |
| Hamilton_Niagara_2021_2 | no | 278 | 49.3 | 20210525 |
| GTA_2023 | no | 4,648 | 869.9 | 20230511 |

### buildings.parquet
- `bid` Overture id; `wkb` polygon in EPSG:2958 (the 18 multipolygons keep their largest part; no invalid polygons were found); `x`,`y` centroid; `lon`,`lat`; `tile`; `area_m2`; `edge`.
- From Overture: `class`, `subtype`, `height` (present for 71.5%), `num_floors` (5.5%), `roof_shape`, `src` (first source: OpenStreetMap 917,367, Microsoft ML Buildings 239,255).
- `city` (municipality by point-in-polygon on Overture division areas; City of Toronto's former boroughs are folded into "Toronto"), `borough` (Toronto only: Old Toronto, North York, Scarborough, Etobicoke, York, East York), `county` (upper tier, e.g. Peel Region).
- `n_addr` = number of distinct civic addresses (number + street) matched to the footprint. Units do not count: a house with a basement unit is 1, a 300-unit tower at one civic number is 1. `n_addr_pts` = matched address rows including units. `n_streets`.
- Primary matched address (the closest one; lowest number on ties): `number`, `street` (Overture spelling), `street_disp`, `postcode`, `community`, `addr_city`, `key`, `addr_dist` (m, 0 = point inside the footprint), `addr_how` (see `bid_how`).
- `addr_all`: list of "NUMBER|street_disp" for every civic address on the footprint (first 60). `addr_mixed_parity`: odd and even numbers of one street on one footprint (19,776 buildings), usually a sign of a wrong match.

### addresses.parquet
- `number` civic number as an uppercase string ("217", "12A", "231 1/2"; Overture writes "12.0 A", kept in `number_ov`), `street` (Overture spelling, e.g. "Airdrie RD"), `street_disp` (display form, "Airdrie Rd"), `unit`, `postcode`.
- `city` = municipality (Toronto, Mississauga, Brampton, ...). `community` = the place name Overture carries in `address_levels[1]`, title-cased; it is the postal community, not the municipality (North York, Scarborough, Etobicoke, Woodbridge, Maple, Thornhill, Georgetown, Bolton ...). `borough` as for buildings. `city_src`.
- `x`,`y` position used for matching and for `tile`; `x_ov`,`y_ov` the position as published by Overture; `shifted` true where the two differ (Toronto, see below).
- `bid` matched building, `bid_dist` distance to it in metres, `bid_how`: `in` = point inside the footprint; `near` = nearest building within 15 m; `moved` = within 30 m, moved off a building that already had an address onto an address-less neighbour that is at most 8 m farther; `far` = 15-30 m, the address and an address-less building are each other's nearest; null = no building.
- `key` = street key of the contract: lowercase `street_disp` with everything but a-z0-9 removed + "|" + the same for `city` ("airdrierd|toronto"). `aid` Overture address id.

### tiles_todo.parquet
`order`, `tile`, `projects` (core flights available, oldest first), `n_projects`, `projects_extra` (extra flights over the same tile), `n_projects_extra`, `n_buildings_with_address`, `n_houses` (addressed, 40-600 m2), `n_buildings`, `city` (most common among addressed buildings), `toronto` (at least half of the addressed buildings are in the City of Toronto), `dist_km` (from Toronto City Hall), `e_km`, `n_km`.
Order: the 615 Toronto tiles from City Hall outward, then the other 1324 by number of addressed buildings, largest first.

## How long each step took (one process, 4 shared cores)

| step | seconds |
|---|---|
| tiles.parquet from tiles.json and the extra-project listing (listing the six extra folders took about 60 s) | 0.3 |
| download Overture buildings for the lon/lat box (1,186,735 rows, 158 MB) | 9.2 |
| download Overture addresses (2,541,370 rows, 82 MB) | 5.9 |
| download Overture division areas (414 rows) | 1.8 |
| buildings: reproject, largest part, centroid, area, tile, municipality | 24.1 |
| addresses: parse, number and street display forms | 4.4 |
| detect and correct systematic address offsets per municipality | 54.1 |
| municipality by point-in-polygon | 19.7 |
| duplicates | 1.0 |
| address to building match | 8.3 |
| per-building address summary | 26.0 |
| write parquet | 9.1 |
| tiles_todo and statistics | 4.9 |

The whole build is `python3 fetch.py buildings; python3 fetch.py addresses; python3 fetch.py divisions; python3 tiles.py; python3 build.py; python3 readme.py` in `JOB1/prep/` (about 3 minutes).

## What was done to the data

- Bounding box: Overture rows are kept when their `bbox` overlaps the lon/lat box of the extent; then the exact test is on the centroid (buildings) or the point (addresses) in UTM. 1,186,735 buildings fetched, 1,156,622 kept. 2,541,370 addresses fetched, 2,482,165 kept (687 points in New York State across the lake dropped).
- Duplicate addresses: 61 rows repeating the same number, street, unit and community at another location were dropped (first kept). The bigger effect is units: 2,482,165 rows sit on only 1,314,419 distinct points, which is why `n_addr` counts civic addresses, not rows.
- **Toronto address points are displaced in Overture.** Every City of Toronto point sits about 17 m west-south-west of its building. Found by cross-correlating points with footprint centroids per municipality; only Toronto shows it. Adding (16.24, 5.61) m raises the share of points inside a footprint from 32.3% to 84.9%, the same vector is best in every part of the city, and a LiDAR check on one 300 m block in Leaside (83 address points) confirms the footprints are right and the raw points are wrong (footprints as published: 88% of LiDAR returns inside are roof height; corrected address points: 98% land on a roof, raw points: 45%). `x`,`y` carry the corrected position. With the raw positions and a nearest-building rule, 62.6% of Toronto civic addresses land on a different building, so anything matched earlier from raw Overture address points in Toronto (including the 247-house trial fixture) should be re-matched.
- Municipality: 100.0% of addresses get `city` from division polygons (points in slivers between polygons take the nearest municipality within 1 km). Every address also has Overture's own community name; mapped to municipalities it agrees with the polygons for 97.5% (the rest is mostly Thornhill, which straddles Vaughan and Markham, and postal communities that cross borders). Share with a city: 100.0%.
- Match result per civic address: in 63.8%, near 22.1%, none 9.2%, far 2.5%, moved 2.4%. The task's plain rule (inside, else nearest within 15 m) is what `in` and `near` are; `moved` and `far` are additions that raised "detached house with exactly one address" from 83% to 88% of OSM-tagged detached houses. To use only the plain rule, ignore rows with `bid_how` in (`moved`, `far`).
- Street display form: Overture's words are kept; upper-case street types become the usual Canadian short forms (AVE Ave, RD Rd, CRES Cres, CRT Crt, BLVD Blvd, PKY Pkwy, GDNS Gdns, HTS Hts, TERR Terr, SQ Sq, CIR Cir, HWY Hwy), cryptic ones are spelled out (SIDERD Sideroad, TLINE Townline, LANDNG Landing, CRSSNG Crossing, PRMNDE Promenade, PSSGE Passage, LANEWY Laneway, PK Park); directions stay capital (E, W, N, S). 

## Houses per municipality (footprints of 40-600 m2)

(a) exactly one civic address, (b) two or more (semis, rows, multiplexes, and some wrong matches), (c) none.
"points inside" = share of the municipality's civic addresses whose point falls inside a footprint; "no building" = share with no building within reach; "detached = 1" = share of OSM-tagged detached houses that got exactly one address (shown where there are at least 1,000 of them; a rough quality score for the match).

| municipality | (a) one address | (b) 2+ addresses | (c) no address | civic addresses | points inside | no building | detached = 1 | where the address points sit |
|---|---|---|---|---|---|---|---|---|
| Toronto | 304,985 | 58,304 | 39,134 | 483,958 | 84.5% | 0.9% | 90% | inside footprint after offset fix |
| Brampton | 93,665 | 16,005 | 5,598 | 150,367 | 89.1% | 4.5% | 96% | inside footprint |
| Mississauga | 68,925 | 19,136 | 28,609 | 139,808 | 8.1% | 8.5% | 66% | in front of the house (lot frontage) |
| Markham | 58,612 | 8,132 | 9,193 | 89,500 | 80.0% | 2.3% | 89% | inside footprint |
| Vaughan | 52,912 | 7,250 | 11,532 | 83,456 | 73.5% | 3.9% | 83% | inside footprint |
| Burlington | 35,541 | 2,799 | 5,742 | 47,728 | 64.9% | 2.6% | 96% | mixed |
| Oakville | 34,899 | 4,448 | 3,548 | 58,549 | 35.7% | 13.8% | 98% | in front of the house (lot frontage) |
| Richmond Hill | 33,504 | 4,902 | 3,866 | 53,007 | 79.2% | 3.8% | 80% | inside footprint |
| Aurora | 10,515 | 1,905 | 1,089 | 19,301 | 78.5% | 4.2% | 90% | inside footprint |
| Hamilton | 10,366 | 1,166 | 12,824 | 15,797 | 43.0% | 12.0% |  | mixed |
| Newmarket | 8,924 | 1,804 | 664 | 16,104 | 75.8% | 5.8% |  | inside footprint |
| Halton Hills | 7,988 | 1,199 | 11,133 | 17,460 | 2.2% | 22.8% |  | in front of the house (lot frontage) |
| Caledon | 7,743 | 1,562 | 14,539 | 20,163 | 3.0% | 33.9% | 57% | in front of the house (lot frontage) |
| Whitchurch-Stouffville | 6,800 | 1,481 | 4,934 | 13,710 | 48.8% | 10.8% | 61% | mixed |
| Pickering | 6,053 | 1,943 | 1,317 | 26,173 | 32.8% | 49.1% | 88% | footprints largely missing |
| Orangeville | 3,927 | 1,152 | 2,567 | 8,477 | 6.4% | 10.1% |  | in front of the house (lot frontage) |
| King | 3,531 | 181 | 5,628 | 6,137 | 53.3% | 22.4% |  | mixed |
| Milton | 1,452 | 1,195 | 2,650 | 28,458 | 2.7% | 76.1% |  | footprints largely missing |
| Guelph | 1,143 | 62 | 372 | 1,336 | 75.2% | 2.1% |  | inside footprint |
| Whitby | 818 | 436 | 1,394 | 6,157 | 32.6% | 55.2% |  | footprints largely missing |
| Guelph/Eramosa | 761 | 81 | 1,878 | 1,529 | 0.8% | 31.3% |  | in front of the house (lot frontage) |
| Ajax | 621 | 2,730 | 298 | 35,636 | 28.1% | 58.4% |  | footprints largely missing |
| New Tecumseth | 532 | 117 | 2,084 | 2,293 | 2.7% | 48.1% |  | points far from buildings (rural / street-side) |
| Erin | 506 | 30 | 4,367 | 1,554 | 1.0% | 62.1% |  | points far from buildings (rural / street-side) |
| Mono | 455 | 57 | 3,120 | 1,944 | 0.5% | 60.3% |  | points far from buildings (rural / street-side) |
| Puslinch | 360 | 56 | 1,790 | 1,322 | 8.7% | 60.6% |  | points far from buildings (rural / street-side) |
| Adjala–Tosorontio | 213 | 6 | 1,651 | 350 | 24.9% | 34.3% |  | in front of the house (lot frontage) |
| Uxbridge | 198 | 4 | 282 | 725 | 18.5% | 66.8% |  | points far from buildings (rural / street-side) |
| Bradford West Gwillimbury | 88 | 2 | 335 | 128 | 57.0% | 23.4% |  | mixed |
| East Garafraxa | 27 | 1 | 373 | 255 | 1.2% | 88.6% |  | points far from buildings (rural / street-side) |
| Scugog | 17 | 0 | 59 | 171 | 0.6% | 89.5% |  | footprints largely missing |
| Amaranth | 14 | 0 | 411 | 157 | 0.6% | 90.4% |  | points far from buildings (rural / street-side) |
| Niagara-on-the-Lake | 8 | 0 | 849 | 9 | 44.4% | 0.0% |  | mixed |
| (unknown) | 0 | 0 | 572 |  |  |  |  |  |
| **total** | **756,103** | **138,146** | **184,402** | 1,331,719 | 63.8% | 9.2% | 88% | |

All buildings by number of civic addresses: none 229,027, one 777,531, two 105,392, three to eight 41,360, nine or more 3,312.
House-sized footprints (40-600 m2): none 184,402, one 756,103, two 103,011, three or more 35,135.
OSM-tagged semi-detached footprints: 28,018 carry two addresses, 18,029 one (OSM often draws each half separately), 2,939 three or more, 3,761 none.

## Things to know before trusting a match

- **Reliable**: Toronto (after the offset fix), Brampton, Markham, Vaughan, Richmond Hill, Aurora, Newmarket, Burlington, Oakville: points are inside or right at the house.
- **Mississauga, Caledon, Halton Hills, Orangeville, Milton**: few points fall inside a footprint and most are a few metres away (checked by eye on one Mississauga street: the points sit at the lot frontage in front of the house; assumed the same for the others), so the nearest footprint is sometimes the neighbour's. Treat `addr_how != "in"` there as lower confidence, and `addr_mixed_parity` or `n_addr >= 2` on a detached-size footprint as suspect.
- **Footprints are missing** for most of Ajax (3,649 house-sized footprints for 35,636 civic addresses), Milton (5,297 for 28,458), Whitby (2,648 for 6,157) and much of Pickering (9,313 for 26,173). In those places the few footprints that exist collect several addresses each; do not price from them.
- Oshawa, Clarington, Georgina and East Gwillimbury are outside the LiDAR extent. Whitby and Hamilton are only partly inside.
- 2+ addresses on one house-sized footprint is common (138,146 footprints, 15.4% of addressed houses): one outline covers the whole semi or row, so the measured roof is the shared roof, not one unit's.
- Sheds and garages: buildings under 25 m2 or tagged garage/shed/outbuilding only receive an address when no other building is within 15 m.

## LiDAR coverage of addressed buildings

3,850 tiles hold at least one addressed building. 673 of them have no file in the five core projects (60,038 addressed buildings: Brampton 21,748, Newmarket 11,509, Aurora 11,444, Hamilton 4,516, Halton Hills 2,690, Whitchurch-Stouffville 1,656, Whitby 1,316, Guelph 1,227); 1,238 have core LiDAR but fewer than 20 addressed buildings (5,858 buildings, left out).
`tiles_todo.parquet` has the remaining 1,939 tiles with 861,699 addressed buildings (831,731 of them 40-600 m2).

| core project | todo tiles it covers | addressed buildings in them |
|---|---|---|
| GTA2014 | 435 | 171,550 |
| GTA2015 | 1076 | 542,500 |
| HALTON | 333 | 113,334 |
| PEEL | 59 | 10,945 |
| York_2019 | 1367 | 667,109 |

| core flights available for a todo tile | tiles |
|---|---|
| GTA2015 + York_2019 | 893 |
| GTA2014 + York_2019 | 433 |
| HALTON | 333 |
| GTA2015 | 183 |
| PEEL | 54 |
| York_2019 | 36 |
| PEEL + York_2019 | 5 |
| GTA2014 | 2 |

1331 todo tiles (643,739 addressed buildings) have two independent core flights; 608 (217,960) have one, so the contract's confidence 2 ("two flights agree") cannot be reached there with core data alone: all of Halton (Oakville, Burlington, Milton, Halton Hills), and parts of Mississauga and Brampton.

## Extra LiDAR projects (not in tiles.json, found on the same bucket)

Listing the bucket showed six more projects that overlap the extent, with the same tile naming and CRS. They are in `tiles.parquet` with `core=false`; `load.tile_urls(tile)` leaves them out unless called with `extra=True`, so code written for the five core projects is not affected.

- **GTA_2023** (`TRCA/GTA_2023`, flown 2023-05-11): 4,648 tiles inside the extent, 870 GB. One sample (Leaside): about 24 points per m2 (York_2019 has about 16 there), building points already classified (class 6), CRS NAD83(CSRS) UTM 17N + CGVD2013. It covers 1777 of the 1939 todo tiles, so it could serve as the second flight for 448 of the 608 single-flight tiles, and as the most recent roof everywhere. It also reaches north to N 4917 km, beyond this extent.
- BRAMPTON (2015-11), MILTON (2017-11), Lake_Simcoe_2019 (about 4 points per m2 in one sample), Hamilton_Niagara_2021_2 (2021-05), Whitby (2018): fill holes in the core coverage.
- `tiles_todo_extra.parquet`: 169 tiles with at least 20 addressed buildings that only extra projects cover (54,496 addressed buildings: Brampton 21,670, Newmarket 11,486, Aurora 11,417, Hamilton 4,184, Halton Hills 2,592, Whitchurch-Stouffville 1,435).
- One tile each of GTA_2023, BRAMPTON, MILTON and Lake_Simcoe_2019 was opened to check that it reads; Hamilton_Niagara_2021_2 and Whitby were not opened. Density and classification elsewhere are not verified.
- After the extra projects, 213 tiles with addressed buildings still have no LiDAR at all (4,247 addressed buildings, mostly Guelph, Whitby, Guelph/Eramosa, New Tecumseth).

| extra project | todo and todo_extra tiles it covers | addressed buildings in them |
|---|---|---|
| BRAMPTON | 66 | 44,983 |
| GTA_2023 | 1906 | 850,539 |
| Hamilton_Niagara_2021_2 | 40 | 9,821 |
| Lake_Simcoe_2019 | 106 | 27,114 |
| MILTON | 21 | 2,973 |
