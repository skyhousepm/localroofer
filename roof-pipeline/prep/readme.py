import json, re, os
J="roof-pipeline/"
S=json.load(open(J+"prep/stats.json")); NV=json.load(open(J+"prep/naive.json")); T=S["timings"]
ft={k:re.search(r"DONE \w+ (\d+) rows ([\d.]+) s ([\d.]+) MB",open(J+f"prep/raw/{k}.log").read()).groups() for k in ["buildings","addresses","divisions"]}
f=lambda n:f"{n:,}"; p=lambda x:f"{100*x:.1f}%"
pm=S["per_muni"]; mm=S["per_muni_match"]; pl=S["placement"]
def style(c):
    m=mm.get(c); 
    if not m: return ""
    if c in S["shift"]: return "inside footprint after offset fix"
    if m["in"]>=0.7: return "inside footprint"
    if m["in"]>=0.4: return "mixed"
    if m["none"]>=0.45: return "footprints largely missing" if m["civic"]>1.5*max(m["house_footprints"],1) else "points far from buildings (rural / street-side)"
    return "in front of the house (lot frontage)"
rows=[]
tot=dict(one=0,multi=0,none=0)
for c,r in pm.items():
    m=mm.get(c,{}); tot={k:tot[k]+r[k] for k in tot}
    rows.append(f"| {c} | {f(r['one'])} | {f(r['multi'])} | {f(r['none'])} | {f(m['civic']) if m else ''} | {p(m['in']) if m else ''} | {p(m['none']) if m else ''} | {('%.0f%%'%(100*m['det_1'])) if m and m.get('det_1') is not None and m['detached']>=1000 else ''} | {style(c)} |")
tb="\n".join(rows)
proj="\n".join(f"| {k} | {v['tiles']} | {f(v['addr_bldgs'])} |" for k,v in sorted(S["todo_by_project"].items()))
combo="\n".join(f"| {k.replace('+',' + ')} | {v} |" for k,v in S["todo_combo"].items())
nol=", ".join(f"{k} {f(v['addr_bldgs'])}" for k,v in list(S["nocore_by_city"].items())[:8])
X=S["extra"]; tproj="\n".join(f"| {t['project']} | {'yes' if t['core'] else 'no'} | {f(t['files'])} | {t['gb']} | {t['first']}" + (f" to {t['last']}" if t['last']!=t['first'] else "") + " |" for t in sorted(X["tiles_by_project"],key=lambda t:(not t['core'],t['first'])))
xproj="\n".join(f"| {k} | {v['tiles']} | {f(v['addr_bldgs'])} |" for k,v in X["by_project"].items()); xcity=", ".join(f"{k} {f(v['addr_bldgs'])}" for k,v in list(X["todo_extra_by_city"].items())[:6])
sh=S["shift"]["Toronto"]; h=S["house_n_addr"]; bn=S["b_n_addr"]; ch=S["civ_how"]
R=f"""# JOB1/data: tiles, building footprints and addresses for the GTA LiDAR extent

Built 2026-12-27 from Overture Maps release 2026-12-16.0 (buildings, addresses, divisions) and the NRCan LiDAR tile listing (`data-trial/tiles.json`).
Extent: UTM 17N E 566-663 km, N 4791-4879 km. All coordinates are NAD83(CSRS) / UTM zone 17N (EPSG:2958), metres.
Scripts that made everything: `JOB1/prep/` (`tiles.py`, `fetch.py`, `build.py`, `match.py`, `readme.py`); numbers below come from `JOB1/prep/stats.json`.

## Loading one tile (about 10 ms warm, 0.2-0.4 s for the first call in a process)

```python
import sys; sys.path.insert(0, "{J}data")
from load import buildings_for_tile, addresses_for_tile, tile_urls, todo, buildings_table, addresses_table, addresses_for_bids
for bid, poly, n_addr in buildings_for_tile("E6310_N48400"): ...   # shapely Polygon, EPSG:2958
addresses_for_tile("E6310_N48400")       # list of dicts
tile_urls("E6310_N48400")                # COPC URLs of the core flights over the tile, oldest first (extra=True adds GTA_2023 etc.)
todo()                                   # tiles in processing order
```
`buildings.parquet` and `addresses.parquet` are sorted by `tile` with small row groups (4,096 and 16,384 rows), so a tile is one or two row groups.
Without `load.py`: `pq.read_table("buildings.parquet", filters=[("tile","==","E6310_N48400")])`.
A building belongs to the tile holding its centroid. `edge=True` ({f(S['b_edge'])} buildings) means the outline crosses the tile border: the roof needs points from the neighbouring tile too.
Files are replaced atomically (temp name then rename); `load.py` notices a replaced file.

## Files and row counts

| file | rows | size | what |
|---|---|---|---|
| `tiles.parquet` | {f(S['n_tiles'])} | {S['sizes']['tiles.parquet']/1e6:.1f} MB | one row per LiDAR file: {f(sum(t['files'] for t in X['tiles_by_project'] if t['core']))} files of the 5 core projects (4,653 distinct 1 km tiles) plus {f(sum(t['files'] for t in X['tiles_by_project'] if not t['core']))} files of 6 extra projects inside the extent |
| `buildings.parquet` | {f(S['n_buildings'])} | {S['sizes']['buildings.parquet']/1e6:.0f} MB | every Overture building with its centroid in the extent |
| `addresses.parquet` | {f(S['n_addresses'])} | {S['sizes']['addresses.parquet']/1e6:.0f} MB | every Overture address point in the extent ({f(S['n_civic'])} distinct civic addresses on {f(S['n_streets'])} street+city keys; {p(S['units_share'])} of rows are units of a civic address) |
| `tiles_todo.parquet` | {f(S['tiles_todo'])} | {S['sizes']['tiles_todo.parquet']/1e3:.0f} kB | tiles with core LiDAR and at least 20 addressed buildings, in processing order |
| `tiles_todo_extra.parquet` | {f(X['todo_extra_tiles'])} | {S['sizes']['tiles_todo_extra.parquet']/1e3:.0f} kB | same, for tiles that only an extra project covers |

### tiles.parquet
`project`, `core` (true for the five projects of `tiles.json`: GTA2014, GTA2015, PEEL, York_2019, HALTON; false for the extra projects, see "Extra LiDAR projects"), `provider` (bucket folder: NRCAN, TRCA, ON), `tile` ("E6310_N48400" = south-west corner, units of 100 m), `e_km`, `n_km` (south-west corner in km), `url`, `size_bytes`, `flight_date` (YYYYMMDD from the file name; Lake_Simcoe_2019 only gives the year).

| project | core | files | GB | flight dates |
|---|---|---|---|---|
{tproj}

### buildings.parquet
- `bid` Overture id; `wkb` polygon in EPSG:2958 (the {S['n_multipolygon']} multipolygons keep their largest part; no invalid polygons were found); `x`,`y` centroid; `lon`,`lat`; `tile`; `area_m2`; `edge`.
- From Overture: `class`, `subtype`, `height` (present for {p(S['b_height_share'])}), `num_floors` ({p(S['b_floors_share'])}), `roof_shape`, `src` (first source: {", ".join(f"{k} {f(v)}" for k,v in S['b_src'].items())}).
- `city` (municipality by point-in-polygon on Overture division areas; City of Toronto's former boroughs are folded into "Toronto"), `borough` (Toronto only: Old Toronto, North York, Scarborough, Etobicoke, York, East York), `county` (upper tier, e.g. Peel Region).
- `n_addr` = number of distinct civic addresses (number + street) matched to the footprint. Units do not count: a house with a basement unit is 1, a 300-unit tower at one civic number is 1. `n_addr_pts` = matched address rows including units. `n_streets`.
- Primary matched address (the closest one; lowest number on ties): `number`, `street` (Overture spelling), `street_disp`, `postcode`, `community`, `addr_city`, `key`, `addr_dist` (m, 0 = point inside the footprint), `addr_how` (see `bid_how`).
- `addr_all`: list of "NUMBER|street_disp" for every civic address on the footprint (first 60). `addr_mixed_parity`: odd and even numbers of one street on one footprint ({f(S['mixed_parity'])} buildings), usually a sign of a wrong match.

### addresses.parquet
- `number` civic number as an uppercase string ("217", "12A", "231 1/2"; Overture writes "12.0 A", kept in `number_ov`), `street` (Overture spelling, e.g. "Airdrie RD"), `street_disp` (display form, "Airdrie Rd"), `unit`, `postcode`.
- `city` = municipality (Toronto, Mississauga, Brampton, ...). `community` = the place name Overture carries in `address_levels[1]`, title-cased; it is the postal community, not the municipality (North York, Scarborough, Etobicoke, Woodbridge, Maple, Thornhill, Georgetown, Bolton ...). `borough` as for buildings. `city_src`.
- `x`,`y` position used for matching and for `tile`; `x_ov`,`y_ov` the position as published by Overture; `shifted` true where the two differ (Toronto, see below).
- `bid` matched building, `bid_dist` distance to it in metres, `bid_how`: `in` = point inside the footprint; `near` = nearest building within 15 m; `moved` = within 30 m, moved off a building that already had an address onto an address-less neighbour that is at most {S['LAM']:.0f} m farther; `far` = 15-30 m, the address and an address-less building are each other's nearest; null = no building.
- `key` = street key of the contract: lowercase `street_disp` with everything but a-z0-9 removed + "|" + the same for `city` ("airdrierd|toronto"). `aid` Overture address id.

### tiles_todo.parquet
`order`, `tile`, `projects` (core flights available, oldest first), `n_projects`, `projects_extra` (extra flights over the same tile), `n_projects_extra`, `n_buildings_with_address`, `n_houses` (addressed, 40-600 m2), `n_buildings`, `city` (most common among addressed buildings), `toronto` (at least half of the addressed buildings are in the City of Toronto), `dist_km` (from Toronto City Hall), `e_km`, `n_km`.
Order: the {S['tiles_todo_toronto']} Toronto tiles from City Hall outward, then the other {S['tiles_todo']-S['tiles_todo_toronto']} by number of addressed buildings, largest first.

## How long each step took (one process, 4 shared cores)

| step | seconds |
|---|---|
| tiles.parquet from tiles.json and the extra-project listing (listing the six extra folders took about 60 s) | 0.3 |
| download Overture buildings for the lon/lat box ({f(int(ft['buildings'][0]))} rows, {float(ft['buildings'][2]):.0f} MB) | {ft['buildings'][1]} |
| download Overture addresses ({f(int(ft['addresses'][0]))} rows, {float(ft['addresses'][2]):.0f} MB) | {ft['addresses'][1]} |
| download Overture division areas ({ft['divisions'][0]} rows) | {ft['divisions'][1]} |
| buildings: reproject, largest part, centroid, area, tile, municipality | {T['buildings_geom']} |
| addresses: parse, number and street display forms | {T['addresses_parse']} |
| detect and correct systematic address offsets per municipality | {T['shift_detect']} |
| municipality by point-in-polygon | {T['city']} |
| duplicates | {T['dedupe']} |
| address to building match | {T['match']} |
| per-building address summary | {T['building_summary']} |
| write parquet | {T['write']} |
| tiles_todo and statistics | {T['todo_stats']} |

The whole build is `python3 fetch.py buildings; python3 fetch.py addresses; python3 fetch.py divisions; python3 tiles.py; python3 build.py; python3 readme.py` in `JOB1/prep/` (about 3 minutes).

## What was done to the data

- Bounding box: Overture rows are kept when their `bbox` overlaps the lon/lat box of the extent; then the exact test is on the centroid (buildings) or the point (addresses) in UTM. {f(S['n_buildings_raw'])} buildings fetched, {f(S['n_buildings'])} kept. {f(S['n_addresses_raw'])} addresses fetched, {f(S['n_addresses'])} kept ({S['n_us_dropped']} points in New York State across the lake dropped).
- Duplicate addresses: {S['n_dup_dropped']} rows repeating the same number, street, unit and community at another location were dropped (first kept). The bigger effect is units: {f(S['n_addresses'])} rows sit on only {f(S['n_points'])} distinct points, which is why `n_addr` counts civic addresses, not rows.
- **Toronto address points are displaced in Overture.** Every City of Toronto point sits about 17 m west-south-west of its building. Found by cross-correlating points with footprint centroids per municipality; only Toronto shows it. Adding ({sh['dx']}, {sh['dy']}) m raises the share of points inside a footprint from {p(sh['in_building_before'])} to {p(sh['in_building_after'])}, the same vector is best in every part of the city, and a LiDAR check on one 300 m block in Leaside (83 address points) confirms the footprints are right and the raw points are wrong (footprints as published: 88% of LiDAR returns inside are roof height; corrected address points: 98% land on a roof, raw points: 45%). `x`,`y` carry the corrected position. With the raw positions and a nearest-building rule, {p(NV['naive_differs_from_corrected'])} of Toronto civic addresses land on a different building, so anything matched earlier from raw Overture address points in Toronto (including the 247-house trial fixture) should be re-matched.
- Municipality: {p(S['city_from_division'])} of addresses get `city` from division polygons (points in slivers between polygons take the nearest municipality within 1 km). Every address also has Overture's own community name; mapped to municipalities it agrees with the polygons for {p(S['division_vs_address_agree'])} (the rest is mostly Thornhill, which straddles Vaughan and Markham, and postal communities that cross borders). Share with a city: {p(S['city_share'])}.
- Match result per civic address: {", ".join(f"{k} {p(v)}" for k,v in ch.items())}. The task's plain rule (inside, else nearest within 15 m) is what `in` and `near` are; `moved` and `far` are additions that raised "detached house with exactly one address" from 83% to 88% of OSM-tagged detached houses. To use only the plain rule, ignore rows with `bid_how` in (`moved`, `far`).
- Street display form: Overture's words are kept; upper-case street types become the usual Canadian short forms (AVE Ave, RD Rd, CRES Cres, CRT Crt, BLVD Blvd, PKY Pkwy, GDNS Gdns, HTS Hts, TERR Terr, SQ Sq, CIR Cir, HWY Hwy), cryptic ones are spelled out (SIDERD Sideroad, TLINE Townline, LANDNG Landing, CRSSNG Crossing, PRMNDE Promenade, PSSGE Passage, LANEWY Laneway, PK Park); directions stay capital (E, W, N, S). 

## Houses per municipality (footprints of 40-600 m2)

(a) exactly one civic address, (b) two or more (semis, rows, multiplexes, and some wrong matches), (c) none.
"points inside" = share of the municipality's civic addresses whose point falls inside a footprint; "no building" = share with no building within reach; "detached = 1" = share of OSM-tagged detached houses that got exactly one address (shown where there are at least 1,000 of them; a rough quality score for the match).

| municipality | (a) one address | (b) 2+ addresses | (c) no address | civic addresses | points inside | no building | detached = 1 | where the address points sit |
|---|---|---|---|---|---|---|---|---|
{tb}
| **total** | **{f(tot['one'])}** | **{f(tot['multi'])}** | **{f(tot['none'])}** | {f(S['n_civic'])} | {p(ch['in'])} | {p(ch['none'])} | {100*mm['(all)']['det_1']:.0f}% | |

All buildings by number of civic addresses: none {f(bn['0'])}, one {f(bn['1'])}, two {f(bn['2'])}, three to eight {f(bn['3-8'])}, nine or more {f(bn['9+'])}.
House-sized footprints (40-600 m2): none {f(h['0'])}, one {f(h['1'])}, two {f(h['2'])}, three or more {f(h['3+'])}.
OSM-tagged semi-detached footprints: {f(mm['(all)']['semi_2'])} carry two addresses, {f(mm['(all)']['semi_1'])} one (OSM often draws each half separately), {f(mm['(all)']['semi_3p'])} three or more, {f(mm['(all)']['semi_0'])} none.

## Things to know before trusting a match

- **Reliable**: Toronto (after the offset fix), Brampton, Markham, Vaughan, Richmond Hill, Aurora, Newmarket, Burlington, Oakville: points are inside or right at the house.
- **Mississauga, Caledon, Halton Hills, Orangeville, Milton**: few points fall inside a footprint and most are a few metres away (checked by eye on one Mississauga street: the points sit at the lot frontage in front of the house; assumed the same for the others), so the nearest footprint is sometimes the neighbour's. Treat `addr_how != "in"` there as lower confidence, and `addr_mixed_parity` or `n_addr >= 2` on a detached-size footprint as suspect.
- **Footprints are missing** for most of Ajax ({f(mm['Ajax']['house_footprints'])} house-sized footprints for {f(mm['Ajax']['civic'])} civic addresses), Milton ({f(mm['Milton']['house_footprints'])} for {f(mm['Milton']['civic'])}), Whitby ({f(mm['Whitby']['house_footprints'])} for {f(mm['Whitby']['civic'])}) and much of Pickering ({f(mm['Pickering']['house_footprints'])} for {f(mm['Pickering']['civic'])}). In those places the few footprints that exist collect several addresses each; do not price from them.
- Oshawa, Clarington, Georgina and East Gwillimbury are outside the LiDAR extent. Whitby and Hamilton are only partly inside.
- 2+ addresses on one house-sized footprint is common ({f(h['2']+h['3+'])} footprints, {p((h['2']+h['3+'])/(h['1']+h['2']+h['3+']))} of addressed houses): one outline covers the whole semi or row, so the measured roof is the shared roof, not one unit's.
- Sheds and garages: buildings under 25 m2 or tagged garage/shed/outbuilding only receive an address when no other building is within 15 m.

## LiDAR coverage of addressed buildings

{f(S['tiles_with_addr_bldg'])} tiles hold at least one addressed building. {f(S['tiles_no_core'])} of them have no file in the five core projects ({f(S['addr_bldgs_no_core'])} addressed buildings: {nol}); {f(S['tiles_lidar_under20'])} have core LiDAR but fewer than 20 addressed buildings ({f(S['addr_bldgs_in_under20'])} buildings, left out).
`tiles_todo.parquet` has the remaining {f(S['tiles_todo'])} tiles with {f(S['todo_addr_bldgs'])} addressed buildings ({f(S['todo_houses'])} of them 40-600 m2).

| core project | todo tiles it covers | addressed buildings in them |
|---|---|---|
{proj}

| core flights available for a todo tile | tiles |
|---|---|
{combo}

{S['todo_by_nproj'].get('2',{}).get('tiles',0)} todo tiles ({f(S['todo_by_nproj'].get('2',{}).get('addr_bldgs',0))} addressed buildings) have two independent core flights; {S['todo_by_nproj'].get('1',{}).get('tiles',0)} ({f(S['todo_by_nproj'].get('1',{}).get('addr_bldgs',0))}) have one, so the contract's confidence 2 ("two flights agree") cannot be reached there with core data alone: all of Halton (Oakville, Burlington, Milton, Halton Hills), and parts of Mississauga and Brampton.

## Extra LiDAR projects (not in tiles.json, found on the same bucket)

Listing the bucket showed six more projects that overlap the extent, with the same tile naming and CRS. They are in `tiles.parquet` with `core=false`; `load.tile_urls(tile)` leaves them out unless called with `extra=True`, so code written for the five core projects is not affected.

- **GTA_2023** (`TRCA/GTA_2023`, flown 2023-05-11): {f([t for t in X['tiles_by_project'] if t['project']=='GTA_2023'][0]['files'])} tiles inside the extent, {[t for t in X['tiles_by_project'] if t['project']=='GTA_2023'][0]['gb']:.0f} GB. One sample (Leaside): about 24 points per m2 (York_2019 has about 16 there), building points already classified (class 6), CRS NAD83(CSRS) UTM 17N + CGVD2013. It covers {X['todo_with_2023']} of the {S['tiles_todo']} todo tiles, so it could serve as the second flight for {X['todo_single_core_with_extra']} of the {X['todo_single_core']} single-flight tiles, and as the most recent roof everywhere. It also reaches north to N 4917 km, beyond this extent.
- BRAMPTON (2015-11), MILTON (2017-11), Lake_Simcoe_2019 (about 4 points per m2 in one sample), Hamilton_Niagara_2021_2 (2021-05), Whitby (2018): fill holes in the core coverage.
- `tiles_todo_extra.parquet`: {X['todo_extra_tiles']} tiles with at least 20 addressed buildings that only extra projects cover ({f(X['todo_extra_addr_bldgs'])} addressed buildings: {xcity}).
- One tile each of GTA_2023, BRAMPTON, MILTON and Lake_Simcoe_2019 was opened to check that it reads; Hamilton_Niagara_2021_2 and Whitby were not opened. Density and classification elsewhere are not verified.
- After the extra projects, {f(S['tiles_no_lidar'])} tiles with addressed buildings still have no LiDAR at all ({f(S['addr_bldgs_no_lidar'])} addressed buildings, mostly {", ".join(list(S['nolidar_by_city'])[:4])}).

| extra project | todo and todo_extra tiles it covers | addressed buildings in them |
|---|---|---|
{xproj}
"""
open(J+"data/README.md.tmp","w").write(R); os.replace(J+"data/README.md.tmp",J+"data/README.md"); print(len(R),'chars')
