# Roof measurement: validation

Generated 2026-12-27T06:19:46 by `python3 validate.py report` from `JOB1/out/validation/` (numbers also in `validation.json`). measure.py version 7.

## What this is and is not

**This is repeatability, not accuracy.** There is no ground truth on this machine: no paid roof report, no roofer's invoice, no tape measure. Everything below compares two independent LiDAR flights (GTA2015, April 2015, leaf-off, and York_2019, Aug-Sep 2019, leaf-on) measured over the **same footprint polygon**. Two flights agreeing shows the measurement is stable. It does not show it is right: any error both flights share (a wrong footprint, a systematic bias in the overhang estimate, a garage counted as house) is invisible here.

## Sample

10 tiles, 10963 addressed house-sized footprints attempted, 10527 measured by both flights.

| tile | area | type | houses | conf 2 | conf 1 | conf 0 | of which flat/mixed | clean-pair median diff | roof plan / footprint |
|---|---|---|---|---|---|---|---|---|---|
| E6020_N48360 | Brampton | newer subdivision | 853 | 662 | 154 | 37 | 9 | 1.20% | 1.106 |
| E6170_N48350 | Etobicoke | post-war suburb | 743 | 316 | 291 | 136 | 81 | 1.64% | 1.124 |
| E6190_N48440 | north Etobicoke | post-war suburb | 665 | 481 | 147 | 37 | 17 | 1.38% | 1.110 |
| E6230_N48510 | Vaughan | newer subdivision | 1161 | 897 | 221 | 43 | 3 | 1.37% | 1.058 |
| E6240_N48340 | Roncesvalles / High Park | old Toronto | 937 | 139 | 362 | 436 | 373 | 2.37% | 1.141 |
| E6280_N48350 | Annex / Seaton Village | old Toronto | 958 | 110 | 150 | 698 | 655 | 1.70% | 1.145 |
| E6310_N48400 | Leaside | post-war suburb | 1407 | 373 | 653 | 381 | 193 | 1.74% | 1.248 |
| E6340_N48360 | Riverdale / Danforth | old Toronto | 1671 | 108 | 366 | 1197 | 1054 | 1.79% | 1.183 |
| E6380_N48550 | Markham (Milliken) | newer subdivision | 1605 | 1337 | 197 | 71 | 1 | 1.23% | 1.113 |
| E6400_N48450 | Scarborough (Kilgreggan) | post-war suburb | 963 | 501 | 353 | 109 | 63 | 1.64% | 1.188 |

Edge-of-tile houses were not completed from neighbouring tiles in this validation run (the batch does that), so they sit in conf 0 here.

## Cross-flight repeatability of `sloped_m2`

Difference = |2019 - 2015| / mean, per house.

| | houses | median abs diff | 90th pct | within 2% | within 3% | within 5% | within 10% |
|---|---|---|---|---|---|---|---|
| every house measured in both flights | 10527 | 1.73% | 6.1% | 56% | 71% | 86% | 97% |
| both flights usable on their own (single-flight conf 1) | 9225 | 1.64% | 5.5% | 58% | 73% | 88% | 98% |
| ... and pitched (flat_share < 0.3) | 7471 | 1.55% | 4.9% | 61% | 76% | 90% | 99% |
| **conf-2 candidates**: ... and no tree flag in either flight | 6149 | 1.41% | 4.3% | 65% | 80% | 93% | 99% |
| tree-flagged in either flight (never conf 2) | 1322 | 2.40% | 7.6% | 43% | 59% | 78% | 95% |
| final conf 2 (candidates within 3%) | 4924 | 1.09% | 2.4% | 81% | 100% | 100% | 100% |
| final conf 1, two flights | 2735 | 3.66% | 7.2% | 24% | 33% | 73% | 98% |
| final conf 0, two flights | 2868 | 2.49% | 9.6% | 43% | 57% | 73% | 91% |

**The key question.** conf 2 is *defined* as two flights within 3%, so "conf-2 houses within 5%" is 100% by construction and says nothing. The honest reading is the candidates row: of houses that both flights could measure cleanly (decided without looking at the other flight), **65% are within 2%, 80% within 3% (these become conf 2), 93% within 5% and 99% within 10%**. Among final conf-2 houses 81% of pairs are within 2% (median difference 1.09%). The published conf-2 value is the mean of the two flights, so its own repeatability error is about half the pair difference: median about 0.5%.

Final confidence over all 10963 attempted footprints: conf 0: 3145, conf 1: 2894, conf 2: 4924. Over pitched single-address houses only: conf 0: 608, conf 1: 2496, conf 2: 4342.

By neighbourhood type (conf-2 candidates):

| | houses | median abs diff | 90th pct | within 2% | within 3% | within 5% | within 10% |
|---|---|---|---|---|---|---|---|
| newer subdivision | 3367 | 1.27% | 3.6% | 71% | 86% | 96% | 100% |
| old Toronto | 538 | 1.99% | 5.6% | 50% | 66% | 87% | 98% |
| post-war suburb | 2244 | 1.58% | 5.0% | 59% | 74% | 90% | 99% |

Other outputs, both flights usable: dominant pitch median difference 0.10 deg (90th percentile 0.60); facet count identical in 66%, within one in 95% (conf 2: 73% / 97%); storeys identical in 95%; eave height median difference 0.04 m. Where the area difference comes from: roof plan area (overhang estimate) median 1.60%, slope factor median 0.20%. Mean signed difference 2019 minus 2015 among candidates: -0.11%. Tree flag raised on 17% of usable 2015 roofs and 17% of 2019 roofs.

## Footprint-error sensitivity

Same points, footprints deliberately spoiled the same way for both flights: `jit` moves every footprint 0.5 m in a random direction, `shrink` pulls every edge in by 0.5 m (as if traced at the walls rather than the eaves).

| footprints | conf-2 candidates within 2% | within 5% | conf 2 count | base conf-2 still conf 2 | base conf-2 now conf 0 | change in published sloped area (median, signed) | median abs change | changed by under 2% | under 5% | footprint area change |
|---|---|---|---|---|---|---|---|---|---|---|
| as delivered | 65% | 93% | 4924 | | | | | | | |
| jit | 64% | 92% | 4834 | 84% | 1% | +1.19% | 2.46% | 41% | 84% | +0.0% |
| shrink | 60% | 92% | 4847 | 80% | 2% | -6.12% | 6.12% | 2% | 33% | -16.9% |

Reading: cross-flight agreement barely moves when the footprints are spoiled, which is exactly why agreement between flights cannot detect footprint error. What matters is the right-hand columns: how far the published area moves when the footprint is wrong. Shrink: a footprint-times-slope method (the first trial) would lose the full footprint-area change in the last column; measuring the roof extent from the points takes back roughly two thirds of it, not all. Jitter: a pure 0.5 m shift leaves footprint area unchanged, so the trial method would hardly move, while this method moves by a couple of percent and reads slightly high (the side that gains roof is counted, a strip of bare ground under 0.5 m wide on the other side is not noticed). Conclusion: a footprint that is off by 0.5 m costs about 2-6% of area, and both flights will agree on the wrong number.

## Roof plan area against footprint area

Pitched, usable houses (n = 7818): `roof_plan_m2 / plan_m2` median **1.122** (10th-90th percentile 1.057-1.278); the equivalent uniform overhang is 0.35 m median. By type: newer subdivision 1.100, old Toronto 1.160, post-war suburb 1.163. `sloped_m2 / plan_m2` median 1.248. The first trial took the footprint as the roof plan, so it under-read these roofs by roughly the overhang ratio.

## The production batch so far

101 tile files (50 tiles), 36135 buildings; conf counts {'0': 22042, '1': 8495, '2': 5598}; flat or mixed roofs (not priced) 20358.

| | houses | median abs diff | within 2% | within 5% | within 10% | pitch diff | facets identical |
|---|---|---|---|---|---|---|---|
| both flights usable | 29158 | 2.06% | 49% | 82% | 97% | 0.20 deg | 55% |
| ... and no tree flag | 18729 | 1.86% | 53% | 85% | 98% | 0.20 deg | 58% |
| conf 2 | 5598 | 1.18% | 78% | 100% | 100% | 0.10 deg | 67% |
| conf 1 (two flights) | 8069 | 3.51% | 28% | 72% | 97% | 0.20 deg | 55% |
| conf 0 (two flights) | 21581 | 2.44% | 44% | 75% | 92% | 0.20 deg | 48% |

## What `sloped_m2` means

`sloped_m2` is the true surface area of the roof planes, out to the drip edge, of the building on that footprint:

    sloped_m2 = roof_plan_m2 x sum over planes of (plane's share of roof points / cos(plane pitch))

- `roof_plan_m2` = footprint area, minus footprint cells where bare ground is seen, plus the covered part of a 1.5 m ring outside the footprint. The covered share of the ring is counted, not traced: roof-plane points per m2 in the ring divided by roof-plane points per m2 inside. Points inside a neighbour's footprint are never used, and a plane piece lying wholly outside the footprint is dropped.
- LiDAR density is uniform in plan, so a plane's share of the points is its share of the plan area; dividing by cos(pitch) turns plan area into surface area. Parts hidden under a tree are given the average slope of the visible parts.
- It includes eave and rake overhang and attached garages or porches that are inside the footprint. It does not include waste, ridge and hip caps, starter courses, or detached garages (they are separate footprints without an address).
- `squares` = sloped_m2 x 10.7639 / 100. For a building with 2+ addresses the export divides by the address count.
- Why this definition: a roofer orders by surface area to the drip edge. The first trial used footprint area x slope factor, which repeats better between flights (the footprint is shared) but reads low by the overhang, 10-20% on these houses. Counting the overhang costs repeatability (it is the main source of the 1.5-2% difference between flights) and buys back most of that bias.

## What 100 independently measured roofs would be compared against

| truth (from a paid aerial report, a roofer's take-off or a tape) | our column | note |
|---|---|---|
| total roof surface area, before waste | `sloped_m2` (public: `sq10` / 10 squares) | the main test. Invoiced squares include 10-15% waste and rounding up to bundles: strip the waste first or compare against the take-off, not the invoice |
| predominant pitch (x/12) | `pitch12` (public `pitch12x10` / 10) | |
| number of roof faces | `facets` | ours counts faces of at least 6 m2 and 8% of the roof; a report counts every face, so expect ours lower |
| footprint or roof outline area, if the report gives it | `roof_plan_m2` (and `plan_m2` for the footprint) | separates extent error from slope error |
| storeys | `storeys` | from eave height above ground |

Report per conf level: median signed error (bias), median absolute error, share within 5% and 10%. Draw the 100 across conf 2 / 1 / 0 (for example 50 / 30 / 20) and across old city, post-war and new subdivisions, single-address houses first. For shared roofs compare the whole building, not the per-address share.

## Known biases that repeatability cannot see

- The overhang estimate counts every on-plane return in the ring. A pulse that straddles the eave still returns from the roof, so the roof reads a few centimetres wide on every side (my estimate 0.05-0.1 m, about 1-3% of area, unverified).
- The ring stops 1.5 m outside the footprint. A roof that runs further (porch, carport, addition not in the footprint) is cut there; when the outer 0.3 m of the ring is as full as the roof the house gets conf 0 "roof extends past footprint".
- Footprint errors common to both flights: see the sensitivity table. A footprint that includes a neighbour's part, or a semi split in the wrong place, moves the answer and both flights agree on the wrong value.
- Both flights are old: April 2015 and Aug-Sep 2019. Additions and rebuilds since 2019 are not seen. A change between 2015 and 2019 shows as disagreement (conf 1 or 0).
- Flight lines inside one flight are shifted against each other by 0.1-0.35 m horizontally (median 0.18 m in GTA2015, 0.11 m in York_2019). The pipeline measures this per house from matching planes and shifts the lines together before fitting; where that fails (4-9% of houses) lines are fitted separately.

## How far the answer follows the footprint (the main open accuracy risk)

`roof_plan_m2` is "roof-plane area found inside the footprint and up to 1.5 m outside it". It is not independent of the footprint:

- Inside the footprint everything counts as roof unless a 0.5 m cell shows bare ground and no roof within a cell of it. A strip of ground narrower than about 0.5 m along a footprint edge is not noticed.
- Outside it, on-plane returns are found well past the eaves on many houses: on the Leaside tile the outermost 0.3 m of the ring (1.2-1.5 m out) still holds a quarter of roof density for the median house. I did not establish what these are (porch and carport roofs continuing a main plane, footprints drawn short of an addition, or shrubs and branches that happen to lie on the downward extension of a roof plane next to the eave). The third kind would inflate the area.
- Extra test on the Leaside tile, GTA2015 only: footprints shrunk 0.5 m (area x0.80) gave roof plan x0.90; grown 0.5 m (area x1.22) gave x1.12. On the 80 cleanest detached houses (nothing in the outer ring, no tree, fit over 90%): x0.96 and x1.13. So roughly half of a uniform footprint error passes into the area. A footprint traced 0.5 m too big or too small moves `sloped_m2` by about 5-12%, and both flights agree on it.
- The typical roof plan / footprint ratio reported above (about 1.1-1.25 depending on the neighbourhood) therefore carries an uncertainty of several percent that no cross-flight statistic can narrow. This is the first thing a truth set would settle, and the correction is a single multiplier per footprint source if it turns out biased.
- A variant that trusts only the footprint core (shrunk 0.75 m) and counts everything else against the core's density was tried: on clean houses grow improved to x1.05 and shrink to x0.97, on all houses nothing changed (x0.89 / x1.11), and cross-flight repeatability got worse (clean-pair median 2.5% against 1.7%). Not adopted.

## Known failure cases

- Flat and mixed roofs: plane fitting works but "squares of shingle" is the wrong product; the export sets conf 0 when `flat_share` >= 0.3. In the downtown core this is two thirds of footprints.
- Shared roofs (semis, rows, 2+ addresses on one footprint): split evenly by address count, which is wrong for unequal units; conf at most 1. Row blocks over 600 m2 are not measured at all.
- Trees: a roof mostly under canopy in the leaf-on flight is measured from the leaf-off flight only (conf 1). Under evergreen canopy in both flights it is conf 0.
- Roofs with many small faces, dormers, turrets, curved or very steep (over 65 degrees) surfaces: the non-planar parts are given the average slope of the rest; `fit_pct` drops, under 60% is conf 0.
- Footprint much larger than the roof (decks or carports traced in) or much smaller: conf 0 ("footprint larger than roof", "roof extends past footprint").
- Ground reference on steep lots: `eave_m`, `ridge_m` and `storeys` use the median ground height within 8 m, so walk-out basements read a storey high or low. Area is not affected.
- Tile edges: the batch completes edge houses with a strip from the neighbouring tile; if that tile is missing for the flight the house is conf 0 "cut by tile edge".
- Only GTA2015 and York_2019 were validated against each other. GTA2014, PEEL and HALTON tiles run through the same code but their strip alignment and density were not checked.

## Tried and rejected

- Per-flight plane fitting without separating flight lines (the first trial's approach): fit dropped to 13-20% on steep roofs in GTA2015 because the two lines sit 0.2-0.35 m apart. This is also why the trial's facet count was unstable (each face found twice).
- Roof edge located per footprint side from the outermost roof points: noisier (3.8% median difference in roof plan area on the Leaside tile against 1.7-2.0% for counting), because porches and partial overhangs break the "one edge position per side" assumption.
- Area of the morphologically closed point raster: 2.7-3.1% median difference, and it needs a density-dependent edge correction (2019 read 2.9% larger than 2015 without one).
- Facet threshold: faces of at least 4 m2 and 3% of the roof agreed between flights in 44% of houses; 6 m2 and 8% in 67% (96% within one), so that is what `facets` reports.

## Air-photo check of the roof outline (Toronto, 165 random buildings)

`photocheck/`: 165 priced Toronto buildings drawn at random (seed 20261228, outside the tiles used while building the
method). The roof of each was traced by hand on the City of Toronto's 2024 air photo (8 cm) by tracers who could not
see the measurement; 24 were traced a second time by another tracer on the 2025 photo. It checks the roof's area seen
from above and its flat parts. It does not check pitch.

| group | n | median (survey / photo) | within 5% | within 10% | over 20% off |
|---|---|---|---|---|---|
| two tracings of the same roof (the check's own noise) | 24 | +0.9% | 62% | | |
| stands alone, one estimate (conf 2) | 93 | +1.9% | 66% | 88% | 3 |
| stands alone, range (conf 1) | 35 | +2.5% | 37% | 54% | 11 |
| attached (semi or row): share by address count against the traced unit | 17 | -4.9% | | 41% | |

Reading: for one-estimate houses the survey outline agrees with the photo about as well as two tracings agree with each
other, so the check cannot show a 5% miss; it shows no large bias. The range group holds the real errors: houses
rebuilt or extended after the newest survey flight over them (2015 or 2019 where the 2023 flight is not used), and
flat-roofed buildings whose open-map outline covers only part of the roof. Splitting an attached roof by address
count is often wrong by more than 10%.
