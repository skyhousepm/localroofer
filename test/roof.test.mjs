// Run with `npm test` (node --test). Node strips the TypeScript types itself; no build step.
import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import {
  priceRoof, priceAllMaterials, roofShape, pitchMultiplier, storeyMultiplier, complexityMultiplier,
  splitRoof, hasFlatPart, isUnsplitFlatRoof, flatSpread, rangeFor, flatSentence, explainPrice, FLAT_MATERIAL_ID,
  noPriceReason, formatPrice, formatPitch, formatStoreys,
  priceBreakdown, breakdownOf, shareOut, secondMaterialError, secondMaterialErrorWords, maxSecondSqFt, parseSqFt, MIN_MAIN_SQFT,
  roundSqFt, formatSqFt, formatSquaresAsSqFt, formatM2AsSqFt, formatPerSqFt, perSquareWordsToSqFt, formatLineRange,
} from "../lib/roofPricing.ts";
import {
  createRoofLookup, fnv1a, shardFor, streetKey, parseAddress, streetFilePrefixes, describeSurvey, surveyYears, surveyAgeNote, addressIsApproximate,
  extractPostal, formatPostal, formatAddress,
} from "../lib/roofLookup.ts";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const cfg = JSON.parse(readFileSync(join(root, "lib", "roofPricing.json"), "utf8"));
// The lookup tests read a fixed copy of the 2019 trial (old-format records, 6 items each), not
// public/roofs, so they do not change when a new roof export is synced into the site.
const roofsDir = join(root, "test", "fixtures", "roofs");
const readRoofs = async (p) => (existsSync(join(roofsDir, p)) ? JSON.parse(readFileSync(join(roofsDir, p), "utf8")) : null);
const liveDir = join(root, "public", "roofs");
const readLive = async (p) => (existsSync(join(liveDir, p)) ? JSON.parse(readFileSync(join(liveDir, p), "utf8")) : null);

/** A one-street roof file in memory, for records in the old and the new format. */
function memoryRoofs(records) {
  const key = "teststreetave|toronto";
  const files = {
    "meta.json": { version: 1, generated: "2026-12-27", houses: Object.keys(records).length, streets: 1, shards: 1, coverage: "test", flights: ["GTA2015", "York_2019"] },
    "streets/te.json": [["Test Street Ave", "Toronto", key, 0]],
    "h/0.json": { [key]: records },
  };
  return async (p) => files[p] ?? null;
}

const OFF = { firmEnabled: false };
const ON = { firmEnabled: true };
const near = (actual, expected, tol = 1) => assert.ok(Math.abs(actual - expected) <= tol, `${actual} is not within ${tol} of ${expected}`);

/* ── Pricing ───────────────────────────────────────────────────────── */

// 217 Airdrie Rd in the trial data: 20.4 squares, 5/12, 5 facets, 1 storey, two flights agree
const typical = { squares: 20.4, pitch12: 5, facets: 5, storeys: 1, conf: 2 };

test("typical house: hip waste, no surcharges, ±10% estimate", () => {
  const p = priceRoof(typical, "asphalt", cfg, OFF);
  assert.equal(p.kind, "estimate");
  assert.equal(p.shape, "hip");
  assert.deepEqual([p.factors.waste, p.factors.pitch, p.factors.storey, p.factors.complexity], [0.15, 1, 1, 1]);
  near(p.mid, 20.4 * 1.15 * 610, 5); // 14,310.60
  assert.equal(p.low, 12850); // 12,879.5 rounded down to $50
  assert.equal(p.high, 15750); // 15,741.7 rounded up to $50
  assert.ok(p.low <= p.mid * 0.9 && p.high >= p.mid * 1.1, "rounding never narrows the range");
  near(p.lowWithHst, 12850 * 1.13);
  near(p.highWithHst, 15750 * 1.13);
  assert.equal(formatPrice(p), "$12,850 – $15,750");
});

test("matches the pricing research sanity table (two-storey hip, architectural shingles)", () => {
  for (const [squares, expected] of [[15, 11260], [17.5, 13140], [20, 15010]]) {
    const p = priceRoof({ squares, pitch12: 5.5, facets: 5, storeys: 2, conf: 2 }, "asphalt", cfg, OFF);
    near(p.mid, expected, 10);
  }
});

test("steep roof costs more than the same roof at a moderate pitch", () => {
  const moderate = priceRoof(typical, "asphalt", cfg, OFF);
  const steep = priceRoof({ ...typical, pitch12: 10 }, "asphalt", cfg, OFF);
  assert.equal(steep.factors.pitch, 1.15);
  near(steep.mid, moderate.mid * 1.15, 10);
  assert.equal(pitchMultiplier(6.9, cfg), 1);
  assert.equal(pitchMultiplier(7, cfg), 1.08);
  assert.equal(pitchMultiplier(12, cfg), 1.25);
});

test("storeys and complexity multiply the price", () => {
  assert.equal(storeyMultiplier(1, cfg), 1);
  assert.equal(storeyMultiplier(1.5, cfg), 1.03);
  assert.equal(storeyMultiplier(2, cfg), 1.07);
  assert.equal(storeyMultiplier(3, cfg), 1.15);
  assert.equal(storeyMultiplier(2.5, cfg), 1.07, "an unlisted height uses the step below it");
  assert.equal(roofShape(2, cfg), "gable");
  assert.equal(roofShape(4, cfg), "hip");
  assert.equal(roofShape(10, cfg), "complex");
  assert.equal(complexityMultiplier(9, cfg), 1);
  assert.equal(complexityMultiplier(12, cfg), 1.08);
  assert.equal(complexityMultiplier(16, cfg), 1.15);
  const cutUp = priceRoof({ squares: 30, pitch12: 8, facets: 12, storeys: 2, conf: 2 }, "asphalt", cfg, OFF);
  near(cutUp.mid, 30 * 1.2 * 610 * 1.08 * 1.07 * 1.08, 10);
});

test("old-format record that reads flat (no measured flat part): no price, whatever the confidence", () => {
  const flat = { squares: 24.7, pitch12: 0, facets: 4, storeys: 2, conf: 2 }; // 186 Airdrie Rd in the trial data
  assert.equal(isUnsplitFlatRoof(flat), true);
  assert.equal(hasFlatPart(flat), false);
  assert.deepEqual(priceRoof(flat, "asphalt", cfg, OFF), { kind: "none", reason: "flat_roof" });
  assert.deepEqual(priceRoof(flat, "asphalt", cfg, ON), { kind: "none", reason: "flat_roof" });
});

test("the pricing file documents the flat range rule", () => {
  assert.equal(cfg.range_pct.flat, 0.2);
  assert.ok(cfg.range_pct.flat > cfg.range_pct.conf1, "a roof with a flat part is never tighter than a pitched one");
  near(flatSpread(cfg), 0.32, 0.0001); // (1700 − 900) / (2 × 1250)
  assert.match(cfg.range_rule, /0\.32/);
  assert.match(cfg.flat_rule, /no waste/);
});

// A two-storey semi with a flat rear addition: 19.6 squares in all, 6.1 of them flat, steep front slope
const partFlat = { squares: 19.6, flatSquares: 6.1, pitch12: 8, facets: 4, storeys: 2, conf: 1 };

test("part flat: pitched squares priced as the material, flat squares as membrane", () => {
  assert.deepEqual(splitRoof(partFlat), { pitched: 19.6 - 6.1, flat: 6.1, kind: "part_flat" });
  const p = priceRoof(partFlat, "asphalt", cfg, OFF);
  assert.equal(p.kind, "estimate");
  assert.equal(p.roofKind, "part_flat");
  assert.equal(p.materialId, "asphalt");
  const pitched = 13.5 * 1.15 * 610 * 1.08 * 1.07; // hip waste, 8/12, two storeys
  const flat = 6.1 * 1250 * 1.07; // no waste, storey multiplier only
  near(p.factors.pitchedCost, pitched, 0.01);
  near(p.factors.flatCost, flat, 0.01);
  near(p.mid, pitched + flat, 5);
  assert.deepEqual([p.factors.waste, p.factors.pitch, p.factors.storey, p.factors.complexity], [0.15, 1.08, 1.07, 1]);
  near(p.factors.pitchedSquares, 13.5, 1e-9);
  assert.equal(p.factors.flatSquares, 6.1);
  assert.equal(p.factors.flatPerSquare, 1250);
});

test("part flat: the material choice changes only the pitched part", () => {
  const all = priceAllMaterials(partFlat, cfg, OFF);
  assert.equal(all.length, cfg.materials.length);
  const [asphalt, , metal] = all.map((r) => r.price);
  assert.equal(asphalt.factors.flatCost, metal.factors.flatCost);
  near(metal.factors.pitchedCost / asphalt.factors.pitchedCost, 1400 / 610, 1e-9);
  near(metal.mid - asphalt.mid, metal.factors.pitchedCost - asphalt.factors.pitchedCost, 10);
});

test("part flat: range at least ±20%, wider as the flat share of the price grows, never firm", () => {
  const small = priceRoof({ ...typical, flatSquares: 1.5 }, "asphalt", cfg, OFF); // conf 2, small flat porch roof
  assert.equal(small.rangePct, 0.2, "the floor, even when two flights agree");
  assert.ok(small.low <= small.mid * 0.8 && small.high >= small.mid * 1.2);

  const p = priceRoof(partFlat, "asphalt", cfg, OFF);
  const w = p.factors.flatCost / (p.factors.pitchedCost + p.factors.flatCost);
  near(p.rangePct, 0.15 * (1 - w) + 0.32 * w, 1e-9);
  assert.ok(p.rangePct > 0.2 && p.rangePct < 0.32);
  assert.equal(rangeFor(1, 1000, 0, cfg), 0.15, "no flat part: the confidence band, as before");
  assert.equal(rangeFor(2, 1000, 0, cfg), 0.1);
  assert.equal(rangeFor(1, 9000, 1000, cfg), 0.2);
  near(rangeFor(1, 0, 1000, cfg), 0.32, 1e-9);

  for (const conf of [1, 2]) {
    const firmTry = priceRoof({ ...partFlat, conf }, "asphalt", cfg, ON);
    assert.equal(firmTry.kind, "estimate", "a roof with a flat part never qualifies for a firm price");
    assert.ok(firmTry.high > firmTry.low);
    assert.ok(firmTry.rangePct >= 0.2);
  }
  assert.equal(priceRoof({ ...partFlat, conf: 0 }, "asphalt", cfg, OFF).kind, "none", "confidence 0 still means no price");
});

test("part flat: the homeowner is told in plain words, and the sum is shown", () => {
  const p = priceRoof(partFlat, "asphalt", cfg, OFF);
  assert.equal(flatSentence(p), "Part of this roof is flat (610 sq ft). Flat sections are priced as membrane roofing and vary more, so this range is wider.");
  const lines = explainPrice(p, cfg);
  assert.equal(lines.length, 2);
  assert.match(lines[0], /^Sloped part: 1,350 sq ft \+ 15% waste for a hip roof = 1,550 sq ft to order × \$6\.10 per sq ft for architectural asphalt shingles × 1\.08 for pitch × 1\.07 for height = \$10,940$/);
  assert.match(lines[1], /^Flat part: 610 sq ft × \$12\.50 per sq ft for flat roof membrane × 1\.07 for height = \$8,160/);
  assert.equal(flatSentence(priceRoof(typical, "asphalt", cfg, OFF)), "");
});

// A flat-roofed row house: 12.4 squares, all but 0.4 of them flat
const allFlat = { squares: 12.4, flatSquares: 12.0, pitch12: 0, facets: 1, storeys: 2, conf: 1 };

test("fully flat (pitched part under 1 square): flat-membrane estimate only, no material choice", () => {
  assert.deepEqual(splitRoof(allFlat), { pitched: 0, flat: 12.4, kind: "flat" });
  assert.equal(noPriceReason(allFlat), null);
  const p = priceRoof(allFlat, "asphalt", cfg, OFF);
  assert.equal(p.kind, "estimate");
  assert.equal(p.roofKind, "flat");
  assert.equal(p.materialId, FLAT_MATERIAL_ID);
  near(p.mid, 12.4 * 1250 * 1.07, 5); // the whole roof as membrane, no waste, storey multiplier only
  assert.equal(p.factors.pitchedCost, 0);
  near(p.rangePct, 0.32, 1e-9);
  assert.ok(p.low <= p.mid * 0.68 && p.high >= p.mid * 1.32);
  assert.deepEqual(priceRoof(allFlat, "metal", cfg, OFF), p, "the material makes no difference");
  assert.deepEqual(priceRoof(allFlat, FLAT_MATERIAL_ID, cfg, OFF), p);

  const all = priceAllMaterials(allFlat, cfg, OFF);
  assert.equal(all.length, 1);
  assert.equal(all[0].material.id, FLAT_MATERIAL_ID);
  assert.equal(all[0].material.label, cfg.flat.label);

  assert.equal(priceRoof({ ...allFlat, conf: 2 }, "asphalt", cfg, ON).kind, "estimate", "never firm");
  assert.equal(priceRoof({ ...allFlat, conf: 0 }, "asphalt", cfg, OFF).kind, "none");
  assert.match(flatSentence(p), /^This roof is flat \(1,240 sq ft\)\./);
  assert.deepEqual(splitRoof({ ...allFlat, flatSquares: 11.4 }).kind, "part_flat", "exactly 1 square of pitched roof is priced");
  assert.equal(splitRoof({ ...allFlat, flatSquares: 99 }).flat, 12.4, "never more flat than roof");
});

test("a small flat roof is held at the minimum job", () => {
  const p = priceRoof({ squares: 4.2, flatSquares: 2.0, pitch12: 5, facets: 2, storeys: 1, conf: 1 }, "asphalt", cfg, OFF);
  // 2.2 × 1.10 × 610 + 2.0 × 1250 = 3,976: above the minimum
  assert.equal(p.minJobApplied, false);
  const tiny = priceRoof({ squares: 4.0, flatSquares: 0.5, pitch12: 5, facets: 2, storeys: 1, conf: 1 }, "asphalt", cfg, OFF);
  assert.equal(tiny.minJobApplied, true); // 3.5 × 1.10 × 610 + 0.5 × 1250 = 2,973.50
  assert.equal(tiny.mid, cfg.min_job);
});

test("confidence 2: an estimate range by default, never called firm", () => {
  const p = priceRoof(typical, "asphalt", cfg, OFF);
  assert.equal(p.kind, "estimate");
  assert.equal(p.rangePct, cfg.range_pct.conf2);
  assert.ok(p.high > p.low);
});

test("confidence 2 with the firm-price switch on: one price", () => {
  const p = priceRoof(typical, "asphalt", cfg, ON);
  assert.equal(p.kind, "firm");
  assert.equal(p.low, p.high);
  assert.equal(p.low, p.mid);
  assert.equal(formatPrice(p), "$14,310");
});

test("confidence 1: a wider range, and never firm even with the switch on", () => {
  const two = priceRoof(typical, "asphalt", cfg, OFF);
  for (const opts of [OFF, ON]) {
    const one = priceRoof({ ...typical, conf: 1 }, "asphalt", cfg, opts);
    assert.equal(one.kind, "estimate");
    assert.equal(one.rangePct, cfg.range_pct.conf1);
    assert.ok(one.high - one.low > two.high - two.low, "wider than confidence 2");
    assert.equal(one.mid, two.mid, "same middle, only the range differs");
  }
});

test("confidence 0: no price", () => {
  for (const opts of [OFF, ON]) {
    assert.deepEqual(priceRoof({ ...typical, conf: 0 }, "asphalt", cfg, opts), { kind: "none", reason: "low_confidence" });
  }
  assert.equal(noPriceReason({ ...typical, conf: 0 }), "low_confidence");
});

test("small roofs are held at the minimum job; absurd sizes get no price", () => {
  const small = priceRoof({ squares: 4.5, pitch12: 5, facets: 2, storeys: 1, conf: 2 }, "asphalt", cfg, OFF);
  assert.equal(small.minJobApplied, true);
  assert.equal(small.mid, cfg.min_job);
  assert.equal(priceRoof({ ...typical, squares: 400 }, "asphalt", cfg, OFF).kind, "none");
  assert.equal(priceRoof({ ...typical, squares: 0 }, "asphalt", cfg, OFF).kind, "none");
  assert.equal(priceRoof(typical, "thatch", cfg, OFF).kind, "none");
});

test("every material in the config prices, dearer materials cost more", () => {
  const all = priceAllMaterials(typical, cfg, OFF);
  assert.equal(all.length, cfg.materials.length);
  assert.ok(all.every((r) => r.price.kind === "estimate"));
  const byId = Object.fromEntries(all.map((r) => [r.material.id, r.price.mid]));
  assert.ok(byId.asphalt < byId.premium_asphalt && byId.premium_asphalt < byId.metal);
});

/* ── Square feet, the quote by part, a second material ─────────────── */

test("areas are shown in square feet: nearest 10, nearest 1 under 200 sq ft", () => {
  assert.equal(roundSqFt(1765.28), 1770);
  assert.equal(roundSqFt(199.4), 199);
  assert.equal(roundSqFt(200), 200);
  assert.equal(roundSqFt(204.9), 200);
  assert.equal(roundSqFt(-3), 0);
  assert.equal(formatSqFt(1900), "1,900 sq ft");
  assert.equal(formatSquaresAsSqFt(19), "1,900 sq ft");
  assert.equal(formatSquaresAsSqFt(2.4), "240 sq ft");
  assert.equal(formatSquaresAsSqFt(19.6 - 6.1), "1,350 sq ft");
  assert.equal(formatM2AsSqFt(164), "1,770 sq ft"); // 164 m² × 10.7639
  assert.equal(formatM2AsSqFt(12), "129 sq ft");
  assert.equal(formatPerSqFt(610), "$6.10 per sq ft");
  assert.equal(formatPerSqFt(1400), "$14.00 per sq ft");
  assert.equal(formatPerSqFt(1250), "$12.50 per sq ft");
  assert.equal(
    perSquareWordsToSqFt("about $325 per square, roughly $5,000. A second layer: about $100 more per square. Priced per square foot."),
    "about $3.25 per sq ft, roughly $5,000. A second layer: about $1.00 more per sq ft. Priced per square foot."
  );
  for (const line of [...cfg.could_change, ...cfg.includes].map(perSquareWordsToSqFt)) assert.doesNotMatch(line, /per square(?! f)|m²/);
});

test("no second material: the breakdown total is exactly priceRoof, for every roof and material", () => {
  const roofs = [typical, partFlat, allFlat, { ...typical, conf: 1 }, { squares: 4.5, pitch12: 5, facets: 2, storeys: 1, conf: 2 },
    { squares: 30, pitch12: 8, facets: 12, storeys: 2, conf: 2 }, { squares: 4.2, flatSquares: 2.0, pitch12: 5, facets: 2, storeys: 1, conf: 1 }];
  for (const roof of roofs) {
    for (const m of cfg.materials) {
      for (const opts of [OFF, ON]) {
        const old = priceRoof(roof, m.id, cfg, opts);
        for (const second of [undefined, null]) {
          const b = priceBreakdown(roof, m.id, cfg, opts, second);
          assert.equal(b.kind, "priced");
          assert.deepEqual(b.price, old);
          assert.equal("second" in b.price, false);
          for (const k of ["low", "mid", "high"]) assert.equal(b.lines.reduce((t, l) => t + l[k], 0), old[k], `${k} lines add up`);
          assert.equal(b.totalSqFt, Math.round(roof.squares * 100));
        }
      }
    }
  }
  assert.deepEqual(priceBreakdown({ ...typical, conf: 0 }, "asphalt", cfg, OFF), { kind: "none", reason: "low_confidence" });
});

test("part flat: one line per part, with its area, material and a range that adds up to the total", () => {
  const b = priceBreakdown(partFlat, "asphalt", cfg, OFF);
  assert.deepEqual(b.lines.map((l) => [l.part, l.label, l.materialName, l.sqFt]), [
    ["sloped", "Sloped part", "Architectural asphalt shingles", 1350],
    ["flat", "Flat part", "Flat roof membrane", 610],
  ]);
  assert.equal(b.totalSqFt, 1960);
  const [sloped, flat] = b.lines;
  assert.equal(sloped.low + flat.low, b.price.low);
  assert.equal(sloped.high + flat.high, b.price.high);
  near(sloped.mid, b.price.factors.pitchedCost, 10);
  near(flat.mid, b.price.factors.flatCost, 10);
  near(sloped.low, b.price.factors.pitchedCost * (1 - b.price.rangePct), 50);
  assert.ok(b.lines.every((l) => l.low % 10 === 0 && l.high % 10 === 0 && l.low < l.mid && l.mid < l.high));
  assert.equal(formatLineRange({ low: 9800, high: 14700 }), "$9,800 – $14,700");
  assert.equal(formatLineRange({ low: 9800, high: 9800 }), "$9,800");

  // Pitched only: one line, the total itself. All flat: one line, the membrane.
  assert.deepEqual(priceBreakdown(typical, "asphalt", cfg, OFF).lines.map((l) => [l.label, l.sqFt, l.low, l.high]), [["Sloped roof", 2040, 12850, 15750]]);
  assert.deepEqual(priceBreakdown(allFlat, "asphalt", cfg, OFF).lines.map((l) => [l.label, l.materialId, l.sqFt]), [["Flat roof", FLAT_MATERIAL_ID, 1240]]);
});

test("shareOut: $10 steps that always add up to the total", () => {
  assert.deepEqual(shareOut(100, [1, 1, 1]), [40, 30, 30]);
  assert.deepEqual(shareOut(12850, [5]), [12850]);
  assert.deepEqual(shareOut(3500, [0, 0]), [3500, 0]);
  for (const [total, weights] of [[19350, [10937.2, 8158.8]], [28900, [7000.01, 3000.5, 1234.56]], [50, [1, 2, 3, 4, 5, 6]]]) {
    assert.equal(shareOut(total, weights).reduce((a, b) => a + b, 0), total);
  }
});

test("second material on part of the sloped roof: each portion priced on its own area", () => {
  // 300 sq ft of steel on the part-flat semi: 1,050 sq ft stays asphalt, 610 sq ft flat
  const b = priceBreakdown(partFlat, "asphalt", cfg, OFF, { materialId: "metal", sqFt: 300 });
  assert.equal(b.kind, "priced");
  const k = 1.15 * 1.08 * 1.07; // hip waste × 8/12 pitch × two storeys, the same for both sloped portions
  const main = 10.5 * 610 * k, second = 3 * 1400 * k, flat = 6.1 * 1250 * 1.07;
  assert.deepEqual(b.lines.map((l) => [l.part, l.label, l.materialId, l.sqFt]), [
    ["sloped", "Sloped part, main material", "asphalt", 1050],
    ["sloped_second", "Sloped part, second material", "metal", 300],
    ["flat", "Flat part", FLAT_MATERIAL_ID, 610],
  ]);
  near(b.lines[0].cost, main, 0.01);
  near(b.lines[1].cost, second, 0.01);
  near(b.lines[2].cost, flat, 0.01);
  near(b.price.mid, main + second + flat, 5);
  assert.deepEqual(b.price.second, { materialId: "metal", sqFt: 300, squares: 3, perSquare: 1400, cost: b.lines[1].cost });
  assert.equal(b.totalSqFt, 1960);

  // Same range rule as before: sloped dollars keep the confidence band, flat dollars the membrane spread
  const w = flat / (main + second + flat);
  near(b.price.rangePct, Math.max(0.2, 0.15 * (1 - w) + 0.32 * w), 1e-9);
  assert.equal(b.price.low, Math.floor(((main + second + flat) * (1 - b.price.rangePct)) / 50) * 50);
  assert.equal(b.price.high, Math.ceil(((main + second + flat) * (1 + b.price.rangePct)) / 50) * 50);
  for (const key of ["low", "mid", "high"]) assert.equal(b.lines.reduce((t, l) => t + l[key], 0), b.price[key], `${key} lines add up`);

  // Steel costs more than asphalt, so the total goes up by the difference on those 3 squares
  const plain = priceRoof(partFlat, "asphalt", cfg, OFF);
  near(b.price.mid - plain.mid, 3 * (1400 - 610) * k, 10);
  assert.equal(b.price.factors.flatCost, plain.factors.flatCost);

  // No flat part: two lines. Never a firm price, because the area is typed, not measured.
  const two = priceBreakdown(typical, "asphalt", cfg, ON, { materialId: "metal", sqFt: 500 });
  assert.equal(two.price.kind, "estimate");
  assert.deepEqual(two.lines.map((l) => [l.label, l.sqFt]), [["Sloped roof, main material", 1540], ["Sloped roof, second material", 500]]);
  near(two.price.mid, (15.4 * 610 + 5 * 1400) * 1.15, 5);
  assert.equal(two.price.rangePct, 0.1);
  assert.equal(two.lines[0].low + two.lines[1].low, two.price.low);

  const words = explainPrice(b.price, cfg);
  assert.equal(words.length, 3);
  assert.match(words[0], /^Sloped part, main material: 1,050 sq ft \+ 15% waste for a hip roof = 1,210 sq ft to order × \$6\.10 per sq ft for architectural asphalt shingles/);
  assert.match(words[1], /^Sloped part, second material: 300 sq ft \+ 15% waste for a hip roof = 350 sq ft to order × \$14\.00 per sq ft for steel roofing/);
  assert.match(words[2], /^Flat part: 610 sq ft × \$12\.50 per sq ft/);
});

test("second material: the typed area is checked", () => {
  assert.equal(MIN_MAIN_SQFT, 100);
  assert.equal(maxSecondSqFt(partFlat), 1250); // 1,350 sq ft sloped, 100 kept for the main material
  assert.equal(maxSecondSqFt(typical), 1940);
  assert.equal(maxSecondSqFt(allFlat), 0);
  const err = (roof, sqFt, materialId = "metal") => secondMaterialError(roof, "asphalt", { materialId, sqFt }, cfg);
  assert.equal(err(partFlat, 300), null);
  assert.equal(err(partFlat, 1), null);
  assert.equal(err(partFlat, 1250), null);
  assert.equal(err(partFlat, 1251), "too_large");
  assert.equal(err(partFlat, 0), "too_small");
  assert.equal(err(partFlat, -5), "too_small");
  assert.equal(err(partFlat, 300.5), "not_a_whole_number");
  assert.equal(err(partFlat, NaN), "not_a_whole_number");
  assert.equal(err(partFlat, "300"), "not_a_whole_number");
  assert.equal(err(partFlat, 300, "asphalt"), "same_material");
  assert.equal(err(partFlat, 300, "thatch"), "unknown_material");
  assert.equal(err(allFlat, 300), "no_sloped_part");

  assert.deepEqual(priceBreakdown(partFlat, "asphalt", cfg, OFF, { materialId: "metal", sqFt: 5000 }), { kind: "invalid_second", error: "too_large" });
  assert.deepEqual(priceBreakdown(partFlat, "asphalt", cfg, OFF, { materialId: "metal", sqFt: 0 }), { kind: "invalid_second", error: "too_small" });
  assert.deepEqual(priceBreakdown(allFlat, "asphalt", cfg, OFF, { materialId: "metal", sqFt: 300 }), { kind: "invalid_second", error: "no_sloped_part" });
  assert.deepEqual(priceBreakdown({ ...partFlat, conf: 0 }, "asphalt", cfg, OFF, { materialId: "metal", sqFt: 300 }), { kind: "none", reason: "low_confidence" });

  assert.equal(parseSqFt("300"), 300);
  assert.equal(parseSqFt(" 1,200 sq ft "), 1200);
  assert.ok([parseSqFt(""), parseSqFt("abc"), parseSqFt("30.5"), parseSqFt("-30"), parseSqFt("3e2"), parseSqFt("1,20")].every(Number.isNaN));
  assert.match(secondMaterialErrorWords("too_large", partFlat), /from 1 to 1,250 sq ft/);
  assert.match(secondMaterialErrorWords("not_a_whole_number", partFlat), /whole number of square feet, from 1 to 1,250/);
});

test("words", () => {
  assert.equal(formatPitch(5.4), "5/12");
  assert.equal(formatPitch(0.1), "Flat");
  assert.equal(formatStoreys(1.5), "1½ storeys");
});

/* ── Address reading ───────────────────────────────────────────────── */

test("shard rule: FNV-1a 32-bit over UTF-8 bytes", () => {
  assert.equal(fnv1a(""), 2166136261);
  assert.equal(fnv1a("a"), 0xe40c292c);
  assert.equal(fnv1a("foobar"), 0xbf9cf968);
  assert.equal(streetKey("Airdrie Rd", "Toronto"), "airdrierd|toronto");
  assert.equal(shardFor("airdrierd|toronto", 8), 0);
  assert.equal(shardFor("kingsdaleave|toronto", 8), 2);
});

test("parseAddress: numbers, letters, units, commas", () => {
  assert.deepEqual(parseAddress("217 airdrie rd")[0], { number: "217", tokens: ["airdrie", "rd"], tail: [] });
  assert.deepEqual(parseAddress("37 Kilgreggan Crescent, Toronto")[0], { number: "37", tokens: ["kilgreggan", "crescent"], tail: ["toronto"] });
  assert.deepEqual(parseAddress("12A Main St").map((p) => p.number), ["12A", "12"]);
  assert.deepEqual(parseAddress("12 a main st")[0], { number: "12A", tokens: ["main", "st"], tail: [] });
  assert.deepEqual(parseAddress("12 a main st")[1], { number: "12", tokens: ["a", "main", "st"], tail: [] });
  assert.equal(parseAddress("12-A Main St")[0].number, "12A");
  assert.equal(parseAddress("3-217 Airdrie Rd")[0].number, "217");
  assert.equal(parseAddress("Unit 3, 217 Airdrie Rd")[0].number, "217");
  assert.equal(parseAddress("#4 217 Airdrie Rd")[0].number, "217");
  assert.equal(parseAddress("apt 4 217 Airdrie Rd")[0].number, "217");
  assert.deepEqual(parseAddress("12 St. Clair Ave W")[0], { number: "12", tokens: ["st", "clair", "ave", "w"], tail: [] });
  assert.deepEqual(parseAddress("44 O'Connor Dr")[0].tokens, ["oconnor", "dr"]);
  assert.equal(parseAddress("Airdrie Rd 217")[0].number, "217");
  assert.equal(parseAddress("airdrie rd")[0].number, null);
  assert.deepEqual(parseAddress("   "), []);
  assert.deepEqual(streetFilePrefixes(["airdrie", "road"]), ["ai"]);
  assert.deepEqual(streetFilePrefixes(["saint", "clair"]).sort(), ["sa", "st"]);
});

test("survey words come from the flights in meta.json", () => {
  assert.deepEqual(surveyYears(["GTA2015", "York_2019"]), [2015, 2019]);
  assert.equal(describeSurvey(["GTA2015", "York_2019"]), "from public aerial survey flights in 2015 and 2019");
  assert.equal(describeSurvey(["York_2019"]), "from a public aerial survey flight in 2019");
  assert.equal(describeSurvey([]), "from public aerial survey flights");
  const byYear = { "2014": 2, "2015": 14957, "2019": 45725, "2023": 383557 };
  const flights = ["GTA2014", "GTA2015", "York_2019", "GTA_2023"];
  assert.deepEqual(surveyYears(flights, byYear), [2015, 2019, 2023]);
  assert.equal(describeSurvey(flights, byYear), "from public aerial survey flights in 2015, 2019 and 2023");
  assert.equal(
    surveyAgeNote(flights, byYear),
    "The newest survey is from 2023. For some roofs an earlier one (2015 or 2019) was the clearest, so recent additions or changes may not be included."
  );
  assert.equal(surveyAgeNote(["York_2019"]), "The latest survey is from 2019, so additions or changes since then are not included.");
  assert.equal(surveyAgeNote([]), "Additions or changes since the survey are not included.");
});

/* ── Lookup against the data in public/roofs ───────────────────────── */

test("finds the contract's example addresses however they are typed", async () => {
  const lookup = createRoofLookup(readRoofs);
  const cases = [
    ["217 airdrie rd", "217 Airdrie Rd, Toronto"],
    ["217 Airdrie Road", "217 Airdrie Rd, Toronto"],
    ["217 AIRDRIE RD., TORONTO, ON M4G 1M9", "217 Airdrie Rd, Toronto"],
    ["217 airdrie road toronto", "217 Airdrie Rd, Toronto"],
    ["217 airdrie", "217 Airdrie Rd, Toronto"],
    ["37 Kilgreggan Crescent, Toronto", "37 Kilgreggan Cres, Toronto"],
    ["37 kilgreggan cr", "37 Kilgreggan Cres, Toronto"],
    ["44 Kingsdale Ave", "44 Kingsdale Ave, Toronto"],
    ["44 kingsdale avenue, north york", "44 Kingsdale Ave, Toronto"],
    ["unit 2, 44 kingsdale av", "44 Kingsdale Ave, Toronto"],
  ];
  for (const [typed, expected] of cases) {
    const r = await lookup.find(typed);
    assert.equal(r.status, "found", `${typed} → ${r.status}`);
    assert.equal(r.house.address, expected);
  }
  const r = await lookup.find("217 airdrie rd");
  assert.deepEqual(r.house.roof, { squares: 20.4, pitch12: 5, facets: 5, storeys: 1, conf: 2, planM2: 164 });
});

test("records in the old format (6 or 7 items) and the new one (8 items) all read", async () => {
  const outline = [-50, -40, 50, -40, 50, 40, -50, 40];
  const lookup = createRoofLookup(
    memoryRoofs({
      "10": [204, 50, 5, 10, 2, 164], // old: no outline, no flat part
      "12": [204, 50, 5, 10, 2, 164, outline], // old: with outline
      "14": [196, 80, 4, 20, 1, 95, outline, 61], // new: outline and flat part
      "16": [196, 80, 4, 20, 1, 95, 0, 61], // new: flat part, no outline (0 holds the 7th place)
      "18": [124, 0, 1, 20, 1, 110, 0, 120], // new: all flat
      "20": [204, 50, 5, 10, 2, 164, outline, 0], // new: 8 items, no flat part
      "22": [100, 50, 2, 10, 1, 80, 0, 500], // nonsense: more flat than roof
    })
  );
  const roof = async (n) => (await lookup.find(`${n} Test Street Ave`)).house.roof;

  assert.deepEqual(await roof(10), { squares: 20.4, pitch12: 5, facets: 5, storeys: 1, conf: 2, planM2: 164 });
  assert.deepEqual(await roof(12), { squares: 20.4, pitch12: 5, facets: 5, storeys: 1, conf: 2, planM2: 164, outline });
  assert.deepEqual(await roof(14), { squares: 19.6, pitch12: 8, facets: 4, storeys: 2, conf: 1, planM2: 95, outline, flatSquares: 6.1 });
  assert.deepEqual(await roof(16), { squares: 19.6, pitch12: 8, facets: 4, storeys: 2, conf: 1, planM2: 95, flatSquares: 6.1 });
  assert.deepEqual(await roof(18), { squares: 12.4, pitch12: 0, facets: 1, storeys: 2, conf: 1, planM2: 110, flatSquares: 12 });
  assert.deepEqual(await roof(20), { squares: 20.4, pitch12: 5, facets: 5, storeys: 1, conf: 2, planM2: 164, outline });
  assert.equal((await roof(22)).flatSquares, 10);

  // Old-format records price exactly as they did before the flat part existed
  const before = priceRoof({ squares: 20.4, pitch12: 5, facets: 5, storeys: 1, conf: 2 }, "asphalt", cfg, OFF);
  for (const n of [10, 12, 20]) {
    const p = priceRoof(await roof(n), "asphalt", cfg, OFF);
    assert.deepEqual(p, before);
    assert.equal(p.roofKind, "pitched");
    assert.equal(p.rangePct, cfg.range_pct.conf2);
    assert.equal(formatPrice(p), "$12,850 – $15,750");
  }
  assert.equal(priceRoof(await roof(10), "asphalt", cfg, ON).kind, "firm", "the firm-price switch still works for a clean pitched roof");

  // New-format records: part flat and all flat
  assert.equal(priceRoof(await roof(14), "asphalt", cfg, OFF).roofKind, "part_flat");
  assert.deepEqual(priceRoof(await roof(16), "asphalt", cfg, OFF), priceRoof(await roof(14), "asphalt", cfg, OFF));
  assert.equal(priceRoof(await roof(18), "asphalt", cfg, OFF).roofKind, "flat");
});

test("the roof data deployed in public/roofs is a readable export", async () => {
  const meta = await readLive("meta.json");
  assert.ok(Number.isInteger(meta.shards) && meta.shards > 0);
  const lookup = createRoofLookup(readLive);
  let checked = 0;
  for (const file of ["ai", "ba", "ki", "ma", "qu"]) {
    const streets = await readLive(`streets/${file}.json`);
    if (!streets) continue;
    const [display, city, key, shard] = streets[0];
    assert.equal(shard, shardFor(key, meta.shards));
    const numbers = Object.keys((await readLive(`h/${shard}.json`))[key]);
    const found = await lookup.find(`${numbers[0]} ${display}, ${city}`);
    assert.ok(found.status === "found" || found.status === "choose", `${numbers[0]} ${display} → ${found.status}`);
    if (found.status === "found") {
      const { roof } = found.house;
      assert.ok(roof.squares >= 0 && (roof.flatSquares ?? 0) <= roof.squares);
    }
    checked++;
  }
  assert.ok(checked > 0, "no street file found in public/roofs");
});

test("an address that is not covered is an answer, not an error", async () => {
  const lookup = createRoofLookup(readRoofs);
  assert.equal((await lookup.find("100 Queen St W, Toronto")).status, "street_not_measured");
  assert.equal((await lookup.find("12 zzzz")).status, "street_not_measured");
  assert.equal((await lookup.find("")).status, "empty");
  assert.equal((await lookup.find("217")).status, "empty");

  const missing = await lookup.find("9999 Airdrie Rd");
  assert.equal(missing.status, "number_not_measured");
  assert.equal(missing.street.display, "Airdrie Rd");
  assert.ok(missing.nearby.length > 0 && missing.nearby.length <= 6);

  const noNumber = await lookup.find("airdrie road");
  assert.equal(noNumber.status, "no_number");
  assert.equal(noNumber.street.display, "Airdrie Rd");

  // Wrong street type: offer what we hold, do not guess silently
  const wrongType = await lookup.find("217 Airdrie Ave");
  assert.equal(wrongType.status, "choose");
  assert.equal(wrongType.options[0].label, "217 Airdrie Rd, Toronto");
});

test("suggestions while typing", async () => {
  const lookup = createRoofLookup(readRoofs);
  const labels = async (typed) => (await lookup.suggest(typed)).map((s) => s.label);
  assert.deepEqual(await labels("217 ai"), ["217 Airdrie Rd, Toronto"]);
  assert.deepEqual(await labels("217 airdrie roa"), ["217 Airdrie Rd, Toronto"]);
  assert.deepEqual(await labels("airdrie"), ["Airdrie Rd, Toronto"]);
  assert.deepEqual(await labels("44 ki"), ["44 Kilgreggan Cres, Toronto", "44 Kingsdale Ave, Toronto"]);
  assert.deepEqual(await labels("44 kin"), ["44 Kingsdale Ave, Toronto"]);
  assert.deepEqual(await labels("9999 airdrie rd"), ["Airdrie Rd, Toronto"]); // street held, number not
  assert.ok((await labels("21 airdrie")).includes("217 Airdrie Rd, Toronto"));
  assert.deepEqual(await labels("5 qu"), []);
  assert.deepEqual(await labels("2"), []);
});

test("a missing or failing data file does not throw away the lookup", async () => {
  const none = createRoofLookup(async () => null);
  assert.equal((await none.find("217 Airdrie Rd")).status, "street_not_measured");
  assert.deepEqual(await none.suggest("217 Airdrie Rd"), []);

  let calls = 0;
  const flaky = createRoofLookup(async (p) => {
    calls++;
    if (calls === 1) throw new Error("network");
    return readRoofs(p);
  });
  await assert.rejects(flaky.find("217 Airdrie Rd"));
  assert.equal((await flaky.find("217 Airdrie Rd")).status, "found", "a failed download is retried, not cached");
});

test("a street name shared by two towns is never answered with the wrong town", async () => {
  // Two towns with a Main St; only Puslinch holds number 12. One shard keeps the fake simple.
  const row = [200, 60, 4, 20, 2, 150];
  const files = {
    "meta.json": { version: 1, generated: "2026-01-01", houses: 3, streets: 2, shards: 1, coverage: "test", flights: ["A_2019"] },
    "streets/ma.json": [
      ["Main St", "Puslinch", streetKey("Main St", "Puslinch"), 0],
      ["Main St", "Markham", streetKey("Main St", "Markham"), 0],
    ],
    "h/0.json": {
      [streetKey("Main St", "Puslinch")]: { "12": row, "14": row },
      [streetKey("Main St", "Markham")]: { "14": row },
    },
  };
  const lookup = createRoofLookup(async (p) => files[p] ?? null);

  // A town we do not hold: no answer, and no "other houses on this street" either
  assert.equal((await lookup.find("12 Main St, Oshawa")).status, "choose");
  assert.equal((await lookup.find("99 Main St, Oshawa")).status, "street_not_measured");
  // No town typed and the name is not unique: the homeowner picks, seeing the town
  const open = await lookup.find("12 Main St");
  assert.equal(open.status, "choose");
  assert.equal(open.options[0].label, "12 Main St, Puslinch");
  assert.equal((await lookup.find("14 Main St")).status, "choose");
  assert.equal((await lookup.find("99 Main St")).status, "street_not_measured");
  // Town typed and matching: answered outright
  const sure = await lookup.find("14 Main St, Markham");
  assert.equal(sure.status, "found");
  assert.equal(sure.house.address, "14 Main St, Markham");
  // A neighbourhood name inside a town we hold counts as that town
  assert.equal((await lookup.find("14 Main St, Unionville")).status, "found");
});

test("a town with approximate address points is flagged from the data file, and only that town", () => {
  const meta = { approx_towns: ["Mississauga"] };
  assert.equal(addressIsApproximate(meta, "Mississauga"), true);
  assert.equal(addressIsApproximate(meta, "Toronto"), false);
  assert.equal(addressIsApproximate(meta, ""), false);
  assert.equal(addressIsApproximate({}, "Mississauga"), false);
  assert.equal(addressIsApproximate(null, "Mississauga"), false);
});

/* ── Postal codes and addresses that exist in two places ───────────── */

test("a postal code is read wherever it is typed, with or without the space, in any case", () => {
  assert.deepEqual(extractPostal("17 Cora Cres M1P 4M5"), { text: "17 Cora Cres", postal: "M1P4M5" });
  assert.deepEqual(extractPostal("17 cora cres, toronto, m1p4m5"), { text: "17 cora cres, toronto", postal: "M1P4M5" });
  assert.deepEqual(extractPostal("17 Cora Cres, Toronto (Scarborough) M1P 4M5"), { text: "17 Cora Cres, Toronto (Scarborough)", postal: "M1P4M5" });
  assert.deepEqual(extractPostal("17 Cora Cres m1p-4m5, Toronto"), { text: "17 Cora Cres, Toronto", postal: "M1P4M5" });
  assert.equal(extractPostal("M1P 4M5 17 Cora Cres").postal, "M1P4M5");
  // the first half alone, and a code still being typed
  assert.deepEqual(extractPostal("17 Cora Cres M1P"), { text: "17 Cora Cres", postal: "M1P" });
  assert.deepEqual(extractPostal("17 Cora Cres m1p 4m"), { text: "17 Cora Cres", postal: "M1P4M" });
  assert.equal(extractPostal("m1p 17 cora cres").postal, "M1P");
  assert.equal(parseAddress(extractPostal("m1p 17 cora cres").text)[0].number, "17");
  // nothing that is not a postal code
  for (const plain of ["217 Airdrie Rd", "12A Main St", "12 St. Clair Ave W", "3-217 Airdrie Rd", "Unit 3, 217 Airdrie Rd", "44 Hwy 7 E", "1 K2 Rd"]) {
    assert.deepEqual(extractPostal(plain), { text: plain, postal: "" });
  }
  assert.equal(formatPostal("m1p4m5"), "M1P 4M5");
  assert.equal(formatPostal("M1P"), "M1P");
  const street = { display: "Cora Cres", city: "Toronto", key: "coracres|toronto", shard: 0 };
  assert.equal(formatAddress("17", street, "M1P4M5", "Scarborough"), "17 Cora Cres, Toronto (Scarborough) M1P 4M5");
  assert.equal(formatAddress("17", street, "M1P4M5", "Toronto"), "17 Cora Cres, Toronto M1P 4M5");
  assert.equal(formatAddress("17", street), "17 Cora Cres, Toronto");
});

/** Cora Cres once; Allen Ave twice (Etobicoke and Old Toronto), number 10 in both places, number 12 in one. */
function postalRoofs() {
  const cora = streetKey("Cora Cres", "Toronto");
  const allen = streetKey("Allen Ave", "Toronto");
  const files = {
    "meta.json": {
      version: 1, generated: "2027-01-02", houses: 5, streets: 2, shards: 1, coverage: "test", flights: ["GTA_2023"],
      places: { M1P: "Scarborough", M8V: "Etobicoke", M4M: "Old Toronto" },
    },
    "streets/co.json": [["Cora Cres", "Toronto", cora, 0]],
    "streets/al.json": [["Allen Ave", "Toronto", allen, 0, ["Etobicoke", "Old Toronto"]]],
    "h/0.json": {
      [cora]: { "17": [204, 50, 5, 10, 2, 150, "M1P4M5"], "19": [210, 50, 5, 10, 2, 150, 0, 30, "M1P4M5|"] },
      [allen]: {
        "10": [180, 60, 4, 20, 2, 120, "M4M1T4"],
        "10~2": [250, 40, 6, 10, 1, 170, 0, 40, "M8V1R8"],
        "12": [190, 60, 4, 20, 2, 120, "M4M1T4|East York"],
      },
    },
  };
  return createRoofLookup(async (p) => files[p] ?? null);
}

test("every result carries the postal code and the community", async () => {
  const lookup = postalRoofs();
  const cora = await lookup.find("17 Cora Cres, Toronto");
  assert.equal(cora.status, "found");
  assert.equal(cora.house.address, "17 Cora Cres, Toronto (Scarborough) M1P 4M5");
  assert.equal(cora.house.postal, "M1P4M5");
  assert.equal(cora.house.community, "Scarborough");
  assert.equal(cora.house.roof.squares, 20.4);
  assert.equal(cora.house.roof.flatSquares, undefined, "the postal code is not read as a flat part");
  // the address as shown can be typed back
  assert.equal((await lookup.find(cora.house.address)).house.address, cora.house.address);
  // a record with a flat part, and a community written on the record ("" = none, or a name)
  const flat = (await lookup.find("19 Cora Cres")).house;
  assert.equal(flat.address, "19 Cora Cres, Toronto M1P 4M5");
  assert.equal(flat.roof.flatSquares, 3);
  assert.equal((await lookup.find("12 Allen Ave")).house.address, "12 Allen Ave, Toronto (East York) M4M 1T4");
});

test("a typed postal code is used when it matches", async () => {
  const lookup = postalRoofs();
  for (const typed of ["17 Cora Cres M1P 4M5", "17 cora cres, toronto, m1p4m5", "17 CORA CRESCENT M1P4M5", "17 cora cres m1p"]) {
    const r = await lookup.find(typed);
    assert.equal(r.status, "found", typed);
    assert.equal(r.house.postal, "M1P4M5", typed);
  }
});

test("a typed postal code that no house at that number has: said plainly, never another house shown as the answer", async () => {
  const lookup = postalRoofs();
  const r = await lookup.find("17 Cora Cres M4B 1B3");
  assert.equal(r.status, "choose");
  assert.equal(r.reason, "postal");
  assert.equal(r.postal, "M4B 1B3");
  assert.deepEqual(r.options.map((o) => o.label), ["17 Cora Cres, Toronto (Scarborough) M1P 4M5"]);
  // a wrong first half is a mismatch too, and both houses of a two-place address are listed
  const two = await lookup.find("10 Allen Ave, Toronto M1P");
  assert.equal(two.reason, "postal");
  assert.equal(two.options.length, 2);
  // data without postal codes: a typed code is ignored, as before
  const old = createRoofLookup(memoryRoofs({ "5": [200, 60, 4, 20, 2, 150] }));
  assert.equal((await old.find("5 Test Street Ave M4B 1B3")).status, "found");
});

test("the same address in two places: no guess, the person picks; a postal code or community goes straight there", async () => {
  const lookup = postalRoofs();
  for (const typed of ["10 Allen Ave", "10 Allen Ave, Toronto", "10 allen avenue toronto"]) {
    const r = await lookup.find(typed);
    assert.equal(r.status, "choose", typed);
    assert.equal(r.reason, "places", typed);
    assert.deepEqual(r.options.map((o) => o.label), ["10 Allen Ave, Toronto (Old Toronto) M4M 1T4", "10 Allen Ave, Toronto (Etobicoke) M8V 1R8"]);
    assert.deepEqual(r.options.map((o) => o.house.roof.squares), [18, 25], "each choice is its own roof");
  }
  const east = await lookup.find("10 Allen Ave M4M 1T4");
  assert.equal(east.status, "found");
  assert.equal(east.house.roof.squares, 18);
  const west = await lookup.find("10 allen ave, toronto, m8v1r8");
  assert.equal(west.status, "found");
  assert.equal(west.house.address, "10 Allen Ave, Toronto (Etobicoke) M8V 1R8");
  assert.equal(west.house.roof.squares, 25);
  assert.equal(west.house.number, "10");
  assert.equal((await lookup.find("10 Allen Ave M8V")).house.roof.squares, 25, "the first half is enough");
  assert.equal((await lookup.find("10 Allen Ave, Etobicoke")).house.roof.squares, 25, "so is the community after a comma");
  // the number that exists once is answered outright
  assert.equal((await lookup.find("12 Allen Ave")).status, "found");
});

test("suggestions show both places, and the communities of a street name that exists twice", async () => {
  const lookup = postalRoofs();
  assert.deepEqual((await lookup.suggest("10 Allen")).map((s) => s.label), [
    "10 Allen Ave, Toronto (Old Toronto) M4M 1T4",
    "10 Allen Ave, Toronto (Etobicoke) M8V 1R8",
  ]);
  assert.deepEqual((await lookup.suggest("10 Allen Ave M8V 1")).map((s) => s.label), ["10 Allen Ave, Toronto (Etobicoke) M8V 1R8"]);
  const street = (await lookup.suggest("Allen"))[0];
  assert.equal(street.label, "Allen Ave, Toronto");
  assert.equal(street.note, "In Etobicoke and Old Toronto");
  assert.equal((await lookup.suggest("Cora"))[0].note, undefined);
  // no "10~2" leaks out as a house number
  assert.ok((await lookup.suggest("1 Allen")).every((s) => !s.label.includes("~")));
});

test("a record ending in @X,Y gives the house a position and an air photo", async () => {
  const L = await import("../lib/roofLookup.ts");
  const house = { number: "17", street: { key: "k", display: "Cora Cres", city: "Toronto" }, address: "17 Cora Cres", roof: { squares: 19.9, pitch12: 4.8, facets: 5, storeys: 1, conf: 2, planM2: 163, outline: [74, 40, -90, 2, 70, -41] }, at: [640139, 4847482] };
  const p = L.airPhoto(house);
  assert.ok(p.src.startsWith("https://gis.toronto.ca/") && p.src.includes("bboxSR=2958"));
  assert.ok(p.half >= 14 && p.half <= 60);
  assert.equal(L.airPhoto({ ...house, at: undefined }), null);
});
