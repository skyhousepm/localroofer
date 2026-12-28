# Instant roof price: where the numbers come from (GTA, December 2026)

**How I worked:** web search summaries only. I could not open the pages, so every figure below is what a search summary reported, not text I read myself. All prices are Canadian dollars **before HST**.

## The formula these numbers are built for

```
sloped price = sloped squares × (1 + waste) × per_square × pitch × storey × complexity
flat price   = flat squares × flat.per_square × storey        (no waste, no pitch)
price        = max(sloped price + flat price, min_job)
shown band   = price × (1 ± range), then "+ HST"
range        = range_pct.conf2 or conf1 when the roof has no flat part;
               with a flat part: max(range_pct.flat, sloped share of price × conf band + flat share of price × 0.32)
```

Since the `flat10` change (December 2026) the roof file says how much of each roof is flat (surface under 10 degrees), so flat and part-flat roofs are priced with this formula instead of being sent to a visit. Sloped squares = whole roof − flat squares. If under 1 square is sloped, the whole roof is priced as flat membrane and no material choice is offered. The same rule is coded twice and checked against each other by `pipeline/check_price_rule.mjs`: `lib/roofPricing.ts` on the website and the `PRICE-RULE` block in `page/index.html`.

**`per_square` is a price per ordered square (measured area plus waste), not per measured square.** Published Ontario prices are per measured square foot. I divided them by 1.10 so that a plain gable roof (10% waste) lands exactly on the published figure. If the tool skips the waste step, every price will be about 10% to 20% too low.

## Each number

| Number | Value | Basis | Confidence |
|---|---|---|---|
| Architectural asphalt | $500 / $610 / $770 | Builders Ontario 2026: $5.50 to $8.50 per sq ft of roof before HST, ÷ 1.10. Matches the project's known $550 to $850. | Good |
| Premium asphalt | $700 / $860 / $1,100 | No Ontario price found. Architectural × about 1.4, from a US ratio (designer $7 to $12 vs $4.50 to $7.50) and Greenbuilding Canada's "premium up to $12 per sq ft". | Low |
| Steel | $1,000 / $1,400 / $2,000 | Builders Ontario: steel shingles $11 to $18, standing seam $13 to $22 per sq ft, ÷ 1.10. Their 1,600 sq ft bungalow in standing seam is $32,000 to $39,000 with HST; this formula gives $34,800. | Good |
| Flat membrane | $900 / $1,250 / $1,700 | Builders Ontario $9 to $16 per sq ft; RenoQuotes (Canada) $11 to $25. Priced on measured area. | Medium |
| What is included | see `includes` | Builders Ontario lists one-layer tear-off, disposal, synthetic underlayment, ice and water at eaves and valleys, drip edge, pipe flashings, nails. Vents are my addition (common practice, not confirmed). One other Ontario guide prices tear-off separately at $1 to $3 per sq ft, so not every quote bundles it. | Medium |
| Waste | 10% / 15% / 20% | Several estimating guides agree on the pattern: gable 5 to 10%, hip 10 to 15%, cut-up 15 to 20%. | Good |
| Facet thresholds | hip at 4, complex at 10 | Hip at 4 is geometry. **Complex at 10 is my judgment**: aerial surveys split porches, garages and dormers into extra facets, so 8 would flag ordinary two-storey houses. Tune it so roughly the top fifth of surveyed roofs are "complex". | Low |
| Pitch | 1.08 from 7/12, 1.15 from 9/12, 1.25 from 11/12 | Guides say premiums start at 7/12 or 8/12 (10 to 25%), jump again above 10/12, or 20 to 50% on labour. Labour is under half the price, so I took the lower end. Sloped area already accounts for the extra surface. | Medium |
| Storeys | 1.03 / 1.07 / 1.15 | **No source found.** My estimate of extra ladder, staging and material-handling time. | Low |
| Complexity | 1.08 from 10 facets, 1.15 from 16 | Builders Ontario prices a complex two-storey at $16,000 to $25,000 against $13,000 to $18,000 for a bungalow. Split between storey, waste and this multiplier by judgment. | Low |
| Minimum job | $3,500 | **No source found.** My estimate: crew day, bin, delivery and materials for a garage-sized roof. | Low |
| Band | ±10% (two flights agree), ±15% (one usable) | Area error is under 3% when two flights agree, so the rest is waste class and site conditions. A contractor quoting at the top of a ±10% band who then uses the legal 10% overrun ends at mid × 1.21, still under the "high" per-square price (× 1.26). With one flight, area error of 8 to 10% widens it to 15%. | Medium |
| Band with a flat part | at least ±20%; ±32% for an all-flat roof | Added with the `flat10` change, not by the pricing research. 0.32 is half the published spread of the flat membrane price, (1,700 − 900) / (2 × 1,250): the membrane type (TPO, EPDM, two-ply modified bitumen) is not chosen online, and drainage and what is under the membrane cannot be seen from the air. The sloped dollars keep their ±10% or ±15%; the two are weighted by their share of the price. The ±20% floor is there because two survey flights agree less well on how a roof splits into flat and sloped (each part typically 8 to 9% apart on part-flat roofs, the total 2%). Priced on both flights, 99.6% of part-flat and flat roofs land within 20% of each other. A roof with a flat part never gets a single firm price. | Medium |
| HST | 13%, shown separately | Ontario guides and contractors quote "plus HST". The written contract must still show the tax. | Good |

The band covers measurement and normal site variation. It does **not** cover the `could_change` items (decking, extra layers, chimneys) or the gap between the cheapest and dearest contractor. Those are listed separately so the band stays honest.

## Sanity check: typical Toronto house

15 to 20 squares, 5 to 6/12, two storeys, hip roof, architectural shingles:

| Squares | Before HST | With HST |
|---|---|---|
| 15 | $11,260 | $12,720 |
| 17.5 | $13,140 | $14,840 |
| 20 | $15,010 | $16,960 |

The middle case is $13,140 before HST against the known $13,000 average, and the ±10% band is $11,820 to $14,450. The site's published $8,000 to $16,000 range also fits: a 12-square gable bungalow comes to $8,050. I could not confirm whether the $13,000 average includes HST; if it does, this model runs about 14% above it, which is inside the gap between sources.

## What I could not confirm

- Any GTA-specific surcharge for a second or third storey, a minimum job charge, or a premium asphalt price. These three are estimates.
- Whether GTA contractors bill on measured or ordered squares. Estimating guides say measured area with waste added to the material order; crews are often paid per square laid. The formula above gives the same answer either way for a gable roof.
- Winter pricing. Sources disagree (15 to 25% premium for emergency work; lower off-season labour for planned work), so it is a note, not a multiplier.
- New skylight and added-vent prices, and the cost of full membrane on low slopes. Left without dollar figures.
- The 2024 Ontario Building Code wording on eave protection. The 900 mm / 300 mm rule is from the 2012 text.
- Whether the 10% overrun cap is measured before or after HST.
- Most sources are contractor or lead-generation sites, and Builders Ontario carries much of the weight. Three real GTA quotes would be the best check on these numbers.
