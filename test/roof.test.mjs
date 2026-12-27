// Run with `npm test` (node --test). Node strips the TypeScript types itself; no build step.
import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import {
  priceRoof, priceAllMaterials, roofShape, pitchMultiplier, storeyMultiplier, complexityMultiplier,
  isFlatRoof, noPriceReason, formatPrice, formatPitch, formatStoreys,
} from "../lib/roofPricing.ts";
import {
  createRoofLookup, fnv1a, shardFor, streetKey, parseAddress, streetFilePrefixes, describeSurvey, surveyYears,
} from "../lib/roofLookup.ts";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const cfg = JSON.parse(readFileSync(join(root, "lib", "roofPricing.json"), "utf8"));
const roofsDir = join(root, "public", "roofs");
const readRoofs = async (p) => (existsSync(join(roofsDir, p)) ? JSON.parse(readFileSync(join(roofsDir, p), "utf8")) : null);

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

test("flat roof: no price, whatever the confidence", () => {
  const flat = { squares: 24.7, pitch12: 0, facets: 4, storeys: 2, conf: 2 }; // 186 Airdrie Rd
  assert.equal(isFlatRoof(flat), true);
  assert.deepEqual(priceRoof(flat, "asphalt", cfg, OFF), { kind: "none", reason: "flat_roof" });
  assert.deepEqual(priceRoof(flat, "asphalt", cfg, ON), { kind: "none", reason: "flat_roof" });
});

test("flat-share roof: a pitched roof with a large flat part gets no price", () => {
  const mixed = { ...typical, flatShare: 0.4 };
  assert.equal(isFlatRoof(mixed), true);
  assert.equal(priceRoof(mixed, "asphalt", cfg, OFF).kind, "none");
  assert.equal(priceRoof({ ...typical, flatShare: 0.1 }, "asphalt", cfg, OFF).kind, "estimate");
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
