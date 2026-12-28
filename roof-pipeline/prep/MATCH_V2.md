# Address-to-building assignment, version 2

Version 1 (`match.py`) ties an address point to the footprint it lies in, else to the nearest main footprint within
15 m, then moves some points off doubled footprints. That works where points lie inside footprints. Where points sit
between the street and the house it gives a house its neighbour's address, and where footprints are missing it ties
the address to whichever neighbour still exists. Version 2 (`match_v2.py`) replaces the "nearest" step.

## What the data showed first

- The points of Mississauga, Halton Hills, Orangeville, Milton and Caledon are in good part **not surveyed frontage
  points but positions interpolated by house number along the block**. Test: five consecutive numbers with uneven
  number steps whose positions follow the number steps to within 1 m. Share of such runs: Mississauga 18.4 %, Halton
  Hills 19.6 %, Orangeville 12.2 %, Milton 8.6 %, Caledon 7.3 %; against Brampton 3.6 %, Markham 1.0 %, Oakville
  1.0 %, Burlington 0.2 %. In Mississauga 20 % of the points lie within 6 m of the street centre line (in the roadway)
  and a block's points are often shorter or longer than its row of houses (Gulfstream Way, even side: 35 points over
  218 m for 35 houses over 253 m, so the last point is 37 m from its house). No rule can read the right house off such
  a point; this limits what version 2 gains in those places.
- Oakville and Burlington are real frontage data (points at a constant distance from the centre line, in front of
  their house) and version 1 was already good there.
- `run_tiles.py` measures only footprints that have an address in the version-1 table, so an address that version 2
  ties to a footprint without a version-1 address has no roof measurement yet (5,820 addresses, see below).

## Method

For every address point that is not inside a footprint:

1. **Street frame.** The nearest road segment with the address's own street name (Overture road segments,
   `fetch_roads.py`) gives the direction of the street at the point, the side the point is on and its distance from
   the centre line. A point within 4 m of the centre line, or within 12 m of it on the side where the other parity
   lives, takes the side its house-number parity has on that street (voted per street, at least 80 % agreement).
2. **Candidates**: main footprints within 30 m that are not across the street. For each one the distance and the
   **lateral gap**: how far the point is, measured along the street, from the stretch of street the footprint
   occupies (0 = the footprint is straight behind the point).
3. Eligible when the lateral gap is at most 10 m. Cost = distance + 1.5 x lateral gap.
4. **One minimum-cost assignment** for all points of a municipality together, instead of greedy nearest. A footprint
   takes addresses up to its free capacity at no charge: 1 for an OSM detached house, 2 for a semi, one per 150 m2
   for footprints without a type, one per 60 m2 for terraces and apartment buildings. Points inside the footprint
   come first. Every further address pays a penalty (10 m, less for large footprints). A point stays untied when
   nothing eligible is left under a total cost of 34 m.
5. **One address too many**: an address beyond the free capacity stays only when the footprint is straight behind
   its point (gap at most 1 m) and within 15 m. Otherwise it is untied. This is the rule for missing footprints: an
   address whose own house is not in the footprint data is not put on the neighbour's roof.
6. Sheds and garages only when no main building is within 15 m, and isolated pairs (a lone point and a lone
   address-less footprint that are each other's nearest within 40 m), both as in version 1.

**Keep mode.** Municipalities where at least 60 % of the address points lie inside a footprint (Toronto 85 %,
Brampton 89 %, Markham 80 %, Vaughan 74 %, Richmond Hill 80 %, Burlington 65 %, Aurora 79 %, Newmarket 76 %, Guelph
77 %) keep every version-1 tie except two kinds: the footprint is across the street, or the address is one too many
on a footprint that is not straight behind it (rule 5). Points set free that way, and points version 1 left untied,
go through steps 2 to 6. All other municipalities are re-matched in full. The mode of each municipality is written to
`data/match_v2_modes.json`.

Tried and dropped, each because the simulation below said so: aligning whole street sides by house-number order
(92.4 % right against 97.9 % without it on frontage points), a per-block stretch-and-shift correction of
interpolated points (it also produced clean-looking sequences shifted by exactly one house, which nothing in the data
can verify), and filling address-less houses between two tied neighbours by number order (37 to 90 % of such ties
right, depending on scenario).

## Recovery test (the headline number)

`match_v2_simtest.py`. In Brampton the true footprint of every address whose point lies inside a footprint is known
(132,292 points). Each of those points is moved towards its street to a random place between the centre line and the
front of its building; then both versions tie the moved points. right = the true footprint, wrong = another one.
Markham (70,022 points) was not used while choosing the parameters.

| scenario | city | version 1 right / wrong / untied % | version 2 (full) right / wrong / untied % | version 2 (keep mode) right % |
|---|---|---|---|---|
| frontage placement | Brampton | 93.2 / 4.7 / 2.2 | **97.2** / 1.8 / 1.0 | 95.5 |
| frontage placement | Markham | 92.8 / 5.5 / 1.7 | **96.5** / 2.2 / 1.3 | 94.8 |
| + 2 m noise along the street | Brampton | 91.9 / 6.0 / 2.1 | 96.6 / 2.3 / 1.1 | 94.2 |
| + 2 m noise along the street | Markham | 91.4 / 6.8 / 1.7 | 95.5 / 3.0 / 1.5 | 93.5 |
| + 30 % of 250 m squares lose 85 % of footprints, addresses whose footprint still exists | Brampton | 91.7 / 5.8 / 2.5 | 96.5 / 2.2 / 1.3 | 94.0 |
| same, addresses whose footprint was deleted: share tied anyway (always wrong) | Brampton | **23.8** | **3.8** | 5.1 |
| same | Markham | 24.7 | 3.7 | 5.2 |
| interpolated along the block (stretch +-12 %, shift 5 m, jitter 2 m) | Brampton | 67.8 / 29.7 / 2.6 | 71.1 / 26.0 / 2.9 | 68.8 |
| same | Markham | 66.8 / 31.0 / 2.2 | 69.4 / 26.9 / 3.7 | 67.6 |
| interpolated, stronger (+-20 %, 8 m, 3 m) | Brampton | 52.7 / 44.2 / 3.1 | 53.9 / 41.4 / 4.8 | 53.1 |

Reading: on real frontage points version 2 cuts wrong ties from about 5 % to about 2 %. Where footprints are missing it
ties 4 % of the orphaned addresses instead of 24 %. On interpolated points (the Mississauga kind) it gains 1 to 3
points and stays far from good: a third to a half of such addresses are on the wrong roof under either version.
The simulation is mine; the interpolated scenarios are a guess at how Mississauga's points were made, not a fit to it.

## Before / after, real data

`python3 match_v2_report.py` (numbers below; full output in `match_v2_report.json`). Counts are civic addresses
(number + street). "shared" = share of tied addresses on a footprint with 2 or more addresses (all tied addresses,
not only measured roofs, so it is a little higher than the figures from `merged_v8.parquet`). "det=1" = share of
OSM-tagged detached houses (40-600 m2) with exactly one address. "house0" = house-sized footprints with no address.
"mixed" = footprints with odd and even numbers of one street. "order" = house-number order check, which the
assignment does not use: of three consecutive tied numbers of one street side on three different footprints, the
middle footprint must lie between the outer two; share of triples that fail.

Keep mode (points mostly inside footprints):

| municipality | addresses | tied / untied v1 | tied / untied v2 | shared % v1 | v2 | det=1 % v1 | v2 | det 2+ % v1 | v2 | house0 v1 | v2 | mixed v1 | v2 | order fail % v1 | v2 | detached houses |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Toronto | 483,510 | 479,354 / 4,156 | 473,616 / 9,894 | 34.5 | 33.4 | 89.8 | 90.5 | 5.3 | 4.5 | 33,945 | 34,683 | 8,282 | 7,141 | 7.36 | 6.67 | 249,581 |
| Brampton | 150,367 | 143,536 / 6,831 | 142,813 / 7,554 | 33.7 | 33.0 | 95.7 | 96.3 | 2.2 | 1.7 | 5,103 | 5,087 | 1,098 | 822 | 2.63 | 2.13 | 73,155 |
| Markham | 89,500 | 87,429 / 2,071 | 86,178 / 3,322 | 31.7 | 30.0 | 89.4 | 90.0 | 4.8 | 4.1 | 7,838 | 7,947 | 1,025 | 634 | 5.26 | 4.22 | 35,709 |
| Vaughan | 83,456 | 80,240 / 3,216 | 79,202 / 4,254 | 31.7 | 31.6 | 83.1 | 82.2 | 5.5 | 5.4 | 11,097 | 11,688 | 1,406 | 1,026 | 7.5 | 5.78 | 48,473 |
| Richmond Hill | 53,007 | 50,969 / 2,038 | 50,165 / 2,842 | 32.9 | 30.8 | 79.5 | 80.2 | 6.5 | 5.6 | 3,638 | 3,649 | 299 | 127 | 4.33 | 3.39 | 4,983 |
| Burlington | 47,728 | 46,500 / 1,228 | 46,087 / 1,641 | 21.4 | 20.1 | 95.5 | 96.2 | 2.0 | 1.5 | 5,624 | 5,593 | 230 | 127 | 3.97 | 3.09 | 1,029 |
| Aurora | 19,301 | 18,489 / 812 | 18,094 / 1,207 | 41.3 | 39.0 | 90.1 | 91.1 | 5.1 | 3.5 | 970 | 989 | 135 | 77 | 5.02 | 3.75 | 1,740 |
| Newmarket | 16,104 | 15,178 / 926 | 14,624 / 1,480 | 40.6 | 36.2 | 55.2 | 93.1 | 44.8 | 6.9 | 660 | 676 | 137 | 58 | 6.02 | 4.32 | 29 |

Full re-match:

| municipality | addresses | tied / untied v1 | tied / untied v2 | shared % v1 | v2 | det=1 % v1 | v2 | det 2+ % v1 | v2 | house0 v1 | v2 | mixed v1 | v2 | order fail % v1 | v2 | detached houses |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Mississauga | 139,808 | 127,930 / 11,878 | 115,254 / 24,554 | 44.2 | 42.1 | 66.0 | 66.2 | 11.7 | 8.7 | 27,963 | 33,490 | 4,149 | 3,882 | 13.5 | 9.16 | 27,828 |
| Oakville | 58,549 | 50,491 / 8,058 | 48,580 / 9,969 | 29.3 | 25.1 | 97.7 | 97.2 | 1.2 | 1.1 | 2,767 | 3,180 | 111 | 40 | 1.74 | 1.23 | 6,162 |
| Ajax | 35,636 | 14,842 / 20,794 | 12,423 / 23,213 | 93.5 | 90.2 | - | - | - | - | 290 | 317 | 112 | 64 | 14.53 | 8.52 | 1 |
| Milton | 28,457 | 6,797 / 21,660 | 5,274 / 23,183 | 75.3 | 69.3 | 51.9 | 46.2 | 4.8 | 4.8 | 2,625 | 2,815 | 381 | 293 | 23.17 | 18.08 | 104 |
| Pickering | 26,173 | 13,334 / 12,839 | 11,918 / 14,255 | 51.9 | 45.2 | 88.5 | 87.1 | 5.3 | 5.1 | 1,241 | 1,363 | 57 | 24 | 6.38 | 4.03 | 5,358 |
| Whitby | 6,157 | 2,757 / 3,400 | 2,426 / 3,731 | 69.2 | 63.6 | - | - | - | - | 1,388 | 1,391 | 18 | 9 | 2.8 | 1.74 | 12 |
| Caledon | 20,163 | 13,331 / 6,832 | 12,052 / 8,111 | 40.5 | 37.5 | 57.1 | 56.4 | 9.3 | 7.8 | 14,498 | 15,045 | 250 | 227 | 10.88 | 7.87 | 1,206 |
| Halton Hills | 17,440 | 13,468 / 3,972 | 12,034 / 5,406 | 39.7 | 41.1 | 41.6 | 39.2 | 5.3 | 5.6 | 11,082 | 11,986 | 648 | 635 | 26.65 | 19.95 | 339 |
| Hamilton | 15,797 | 13,905 / 1,892 | 13,493 / 2,304 | 24.1 | 23.7 | 57.5 | 58.0 | 4.4 | 2.8 | 12,773 | 13,044 | 302 | 227 | 11.93 | 8.29 | 181 |
| Whitchurch-Stouffville | 13,710 | 12,231 / 1,479 | 11,532 / 2,178 | 42.3 | 41.3 | 61.4 | 59.3 | 7.6 | 6.8 | 4,881 | 5,200 | 387 | 328 | 15.39 | 12.19 | 1,318 |
| Orangeville | 8,477 | 7,622 / 855 | 6,781 / 1,696 | 47.2 | 44.7 | - | - | - | - | 2,531 | 2,898 | 473 | 412 | 17.26 | 11.83 | 0 |
| **all 33 municipalities** | 1,331,249 | 1,209,233 / 122,016 | 1,173,179 / 158,070 | 35.7 | 34.0 | 88.3 | 88.6 | 5.2 | 4.4 | 174,552 | 185,004 | 19,752 | 16,402 | 6.99 | 5.62 | 458,071 |

What changed for each address (version 1 -> version 2):

| municipality | same footprint | other footprint | lost its tie | gained a tie | now on a footprint with no roof measurement |
|---|---|---|---|---|---|
| Toronto | 469,002 | 3,576 | 6,776 | 1,038 | 681 |
| Brampton | 142,334 | 328 | 874 | 151 | 98 |
| Markham | 85,382 | 578 | 1,469 | 218 | 158 |
| Vaughan | 77,148 | 1,542 | 1,550 | 512 | 195 |
| Mississauga | 100,554 | 12,508 | 14,868 | 2,192 | 2,287 |
| Oakville | 47,913 | 509 | 2,069 | 158 | 70 |
| Ajax | 12,140 | 81 | 2,621 | 202 | 8 |
| Milton | 4,678 | 294 | 1,825 | 302 | 52 |
| Pickering | 11,511 | 261 | 1,562 | 146 | 55 |
| Whitby | 2,377 | 14 | 366 | 35 | 14 |
| all | 1,138,873 | 26,639 | 43,721 | 7,667 | 5,820 |

Reading:

- **Inside-footprint cities are not worse.** Toronto, Brampton, Markham, Richmond Hill, Burlington, Aurora: det=1 up
  0.6 to 1.0 points, shared share down, mixed odd/even footprints down 14 to 58 %, order failures down. 97.8 % of
  Toronto's tied addresses keep their footprint. The one exception is Vaughan: det=1 83.1 -> 82.2 (houses with no
  address 11.4 -> 12.4 %), while its mixed footprints and order failures fall.
- **Mississauga is not fixed.** det=1 stays at 66 %. Version 2 removes pile-ups (houses with 2+ addresses 11.7 ->
  8.7 %, order failures 13.5 -> 9.2 %, mixed 4,149 -> 3,882) by untying 12,676 more addresses, and leaves more houses
  without an address (22.3 -> 25.1 % of detached houses). The cause is the interpolated points, not the rule.
- **Oakville**: already good; 2,069 addresses whose own house is missing from the footprints are no longer put on the
  neighbour (shared 29.3 -> 25.1 %), at the price of some real pairs (see below); det=1 97.7 -> 97.2.
- **Missing footprints**: Ajax keeps 12,423 of 35,636 addresses, Milton 5,274 of 28,457, Whitby 2,426 of 6,157,
  Pickering 11,918 of 26,173.

## Cases looked at by eye (old and new disagree)

Listing by `v2work/eye.py CITY N SEED`: for a street side, each number with its point, position along the street,
and the footprint each version gives (position along the street, area, distance, addresses on it).

Oakville, 6 street sides, 8 ties that differ, version 2 right in 7:
- Northwood Dr 323, Woodstock Trail 2331, Stonecliffe Rd 559 and 563, Maidstone Cres 416, Old Oak Dr 1185 and 1193:
  the point stands in a gap of the footprint row (for example 1185 at 236 m along the street, footprints at 220-230 m
  and 243-252 m). Its house is missing from the data. Version 1 put it on the neighbour, which has its own address
  inside it; version 2 leaves it untied. Right.
- Marlatt Dr 452: the street is built in pairs (444+446, 448+450, 456+458 each share a footprint of 190-240 m2);
  452 lies 5.6 m from the 188 m2 footprint that holds 454, but 1 to 2 m past its end. Version 1 pairs them, version 2
  unties 452. Version 1 right.

Mississauga, 6 street sides:
- Lakeshore Rd W 1717 and 1725, Kingsholm Dr 1113/1115/1131/1167 (seven addresses on one 215 m2 footprint in
  version 1), Burnbrae Dr 3596/3648/3682 (six on a 138 m2 footprint): version 1 piles addresses of houses or
  townhouses that are not in the footprint data on the nearest footprint; version 2 unties most of them. Version 2
  right, although it still leaves 2 or 3 on those footprints.
- Ontario Crt 38 and 42 (court end, three numbers for one 192 m2 footprint): version 1 gives the footprint to 38, the
  next number after 36; version 2 gives it to 42 because 42's point is nearer. Version 1 more plausible.
- Crabtree Cres 3759: point exactly at the joint of two 206 m2 footprints; version 1 pairs 3759 with 3761, version 2
  with 3755 (skipping 3757). Version 1 more plausible.
- Anthony Ave 169: point in the roadway; version 1 picks a footprint that overlaps 173's along the street (probably
  across the street), version 2 one on the right side but where 175 would be. Neither convincing.

So in Mississauga the untied pile-ups are improvements; the 12,508 addresses moved to another footprint are not
clearly better than before.

## Using it in the export

`pipeline/merge_export.py` has a new option, off by default:

    python3 pipeline/merge_export.py --out DIR --merged FILE --tiles-dir out/tiles_v8 --tiles-dir out/tiles_v8_2023 \
        --match-v2 [--addresses-v2 data/addresses_v2.parquet]

With `--match-v2` the addresses come from the version-2 table, the address count per roof (which decides "shared
roof": area split, conf 1 at most) is counted from that table, the merged table's `n_addr` is that count (the tile
outputs carry the version-1 count, kept as `n_addr_v1`), and `stats.json` gets an `address_match` block. Roofs are not
re-measured. Without the flag the output is byte-identical to the script before the change (checked on 971 tile
files: `diff -r` of the two export folders empty, merged tables equal).

Test run on the tiles of Mississauga, Oakville and Ajax/Pickering (971 tile files, 207,966 measured roofs), version 1
-> version 2: addresses exported 268,780 -> 247,562 (Mississauga 120,605 -> 105,241, Oakville 42,890 -> 41,088, Ajax
9,593 -> 7,466, Pickering 11,301 -> 9,954), addresses on shared roofs 96,315 -> 80,406, measured roofs left without an
address 8,478. Output: `out/export_v2test`, `out/merged_v2test.parquet` (and `out/export_v1test` for the same tiles
without the flag).

Not covered: 5,820 addresses now sit on a house-sized footprint that had no address in version 1 and was therefore
never measured (Mississauga 2,287, Toronto 681, Caledon 552). They are not exported until those roofs are measured.
`run_tiles.py` picks the roofs to measure from `n_addr` in `data/buildings.parquet` through `data/load.py`
(`buildings_table` reads the fixed name `buildings.parquet`). To measure them: once no batch is running, make
`load.py` read `buildings_v2.parquet` (same columns, `n_addr` recomputed, `n_addr_v1` added) and re-run the tiles
that contain such buildings with `--force` (rows with `n_addr >= 1` and `n_addr_v1 == 0`), or keep the version-1
measure list and accept that these addresses stay unpublished.

## What is still weak

- Mississauga, Halton Hills, Orangeville, Caledon, Milton: interpolated points. About a third or more of the ties are
  probably on a neighbour's roof under either version (simulation: 26 to 41 % wrong). Fixing it needs better points
  (parcel or building-entrance addresses, or house numbers on OSM buildings), not a better rule. I could not check
  against OSM house numbers: the Overpass host is not reachable from this environment.
- No ground truth for the real outside points anywhere; the recovery rates come from simulated points.
- Pairs and semis drawn as one footprint under 300 m2 with no OSM type: the second address stays only when its point
  is straight in front of the footprint (Marlatt Dr case). In the simulation 90 % of Brampton's OSM semis still get
  both addresses.
- Ajax, Whitby, Milton: most remaining ties are points inside Microsoft ML footprints that merge several houses
  (Ajax: 10,139 of its 12,423 tied addresses are on ML footprints, 9,517 of them shared, median footprint 444 m2).
  They are exported as shared roofs (area split, conf 1 at most). The matcher cannot tell a merged blob from a real
  row; dropping ML footprints that hold 2 or more addresses would leave Ajax about 2,900 addresses.
- Vaughan in keep mode loses 0.9 points of det=1.
- The parity vote is per street name; a street whose odd and even sides swap along its length would be judged wrong.
- Parameters (10 m lateral reach, cost limit 34 m, penalty 10 m, 60 % keep threshold) were chosen on the Brampton
  simulation and the Mississauga counts; Markham confirms the simulation figures.

## Files and commands

    python3 prep/fetch_roads.py            # once: Overture road segments -> prep/raw/segments.parquet (52 MB, 7 s)
    python3 prep/match_v2.py               # -> data/addresses_v2.parquet, data/buildings_v2.parquet, data/match_v2_modes.json
    python3 prep/match_v2_report.py        # before / after tables (1 GB, 1 minute)
    python3 prep/match_v2_simtest.py [--city Markham]     # recovery test (1.5 GB, about 10 minutes)

`match_v2.py` takes about 3 minutes; memory peaks at 3.6 GB for some seconds in the Toronto step (2.1 to 3.1 GB
otherwise). While a measuring batch shares the machine, start it through `prep/v2work/guard.sh 6.5 python3
prep/match_v2.py`: it waits until the other Python processes use less than the given number of GB and marks itself as
the process the kernel stops first if memory runs out, so a batch worker is never the victim.

- `data/addresses_v2.parquet`: same rows, order and columns as `addresses.parquet`; `bid`, `bid_dist`, `bid_how`
  are the version-2 tie (`bid_how`: in, near, street = chosen by street frame where plain nearest would differ, far =
  isolated pair, moved = kept version-1 tie); added `bid_lat` (lateral gap, m), `d_road` (distance to the centre
  line of the own street, m), `frame` (street / road / none), `bid_v1`, `bid_how_v1`.
- `data/buildings_v2.parquet`: same rows, order and columns as `buildings.parquet` with the address summary
  (`n_addr`, `number`, `street`, `addr_all`, `addr_mixed_parity`, ...) recomputed as `build.py` does; added
  `n_addr_v1`.
- `prep/v2work/`: scratch helpers (`city.py`, `sim.py` used by the simulation test, `eye.py` for the case listings,
  `guard.sh`, logs).

## What the export does with an uncertain tie (`pipeline/merge_export.py`, `place_rules`, on with `--match-v2`)

The assignment cannot say which house is which where the points are spaced along the street. The export therefore
decides per address whether the tie is sure enough to show a price.

- **Approximate towns**: municipalities with under 15 % of their address points inside a footprint (Mississauga,
  Milton, Caledon, Halton Hills, Orangeville and some rural townships; the list is written to `meta.json` as
  `approx_towns`). An address there whose point is not inside a footprint gets a price only when the two nearest main
  footprints are within 15 % of the tied one's area, or none is within 35 m; then as a range (conf 1 at most).
  Otherwise conf 0, a visit.
- **Shared roofs** (two or more addresses on one footprint), everywhere: split by address count only when every address
  lies inside the footprint, or the footprint is mapped as a semi, terrace or apartments and the town is not
  approximate. Otherwise conf 0. Before, a detached house that picked up its neighbour's address had its roof halved.

Test of the first rule, `match_v2_ruletest.py`: Brampton's points re-placed by number interpolation, version 2 ties
them, and the measured roof of the tied footprint is compared with the measured roof of the true one
(`out/merged_v8.parquet`, both priced).

| next door within | share shown | shown: roof within 15 % of the true one | shown: off by over 25 % |
|---|---|---|---|
| (no rule) | 100 % | 92.1 % (stronger scenario 86.6 %) | 3.7 % (6.4 %) |
| 25 % | 75 % | 94.4 % (90.3 %) | 1.5 % (2.9 %) |
| **15 %** (used) | 54 % | **97.0 %** (94.4 %) | 0.7 % (1.6 %) |
| 10 % | 38 % | 98.3 % (96.3 %) | 0.6 % (1.5 %) |

Only 53 to 71 % of the shown ties are the right house; the estimate holds because the house next door has the same
roof. The share shown is lower in Mississauga than in Brampton (49 % of addressed footprints pass at 15 %, Brampton
56 %), and shared roofs there drop out as well. The simulated placement is a guess at how those points were made.

Not done: the 5,820 addresses that version 2 ties to a footprint that had no version-1 address were never measured
(`run_tiles.py` measures footprints with a version-1 address). They are not exported.
