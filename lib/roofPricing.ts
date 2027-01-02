/**
 * Roof price from a measured roof. Pure functions, no imports: the numbers
 * come in as a PricingConfig (lib/roofPricing.json, written by the pricing
 * research — see its "sources") so they can be changed without touching code
 * and tested under `node --test`.
 *
 *   pitched part = pitched squares × (1 + waste) × per_square × pitch × storey × complexity
 *   flat part    = flat squares × flat.per_square.mid × storey          (no waste)
 *   price        = pitched part + flat part (never below min_job),
 *                  shown as price × (1 ± range), HST on top.
 *
 * `per_square` is a price per ORDERED square (measured area plus waste), so the
 * waste step must not be skipped. The material choice changes only the pitched
 * part. A roof with a flat part always gets a range (see rangeFor), never a
 * single firm price.
 *
 * A second material on part of the sloped roof (priceBreakdown): the person
 * types that area in sq ft, and each sloped portion is priced with the pitched
 * formula on its own area. Without one, priceBreakdown is priceRoof.
 *
 * People are shown square feet (1 square = 100 sq ft) and prices per sq ft;
 * the records and the pricing file stay in squares.
 *
 * The same rule is written in plain JavaScript in the try-it page (JOB1
 * page/index.html, between PRICE-RULE-BEGIN and PRICE-RULE-END). Change both.
 */

export interface PerSquare {
  low: number;
  mid: number;
  high: number;
}

export interface PricingMaterial {
  id: string;
  label: string;
  per_square: PerSquare;
}

export interface PricingConfig {
  currency: string;
  /** 0.13 in Ontario */
  hst: number;
  prices_include_hst: boolean;
  as_of?: string;
  materials: PricingMaterial[];
  flat?: { label: string; per_square: PerSquare };
  includes: string[];
  /** Extra material ordered for cuts, by roof shape */
  waste: { gable: number; hip: number; complex: number };
  hip_if_facets_at_least: number;
  complex_if_facets_at_least: number;
  pitch_multiplier: { min12: number; mult: number }[];
  /** Keyed by storeys × 10: "10", "15", "20", "30" */
  storey_multiplier: Record<string, number>;
  complexity_multiplier: { min_facets: number; mult: number }[];
  min_job: number;
  /**
   * Half-width of the shown range. conf2 / conf1: a roof with no flat part, by
   * measurement confidence. flat: the least a roof with a flat part ever gets.
   */
  range_pct: { conf2: number; conf1: number; flat?: number };
  /** Plain-words statement of the range and flat rules, for people editing the JSON */
  range_rule?: string;
  flat_rule?: string;
  could_change: string[];
}

export interface RoofInput {
  /** Whole roof surface in roofing squares, pitched and flat parts together (1 square = 100 sq ft) */
  squares: number;
  /** Pitch of the pitched part, rise per 12 */
  pitch12: number;
  facets: number;
  /** 1, 1.5, 2 or 3 */
  storeys: number;
  /** 0 low, 1 medium, 2 high */
  conf: number;
  /** Flat part of the roof (under 10 degrees) in roofing squares, when the roof record carries it (flat10) */
  flatSquares?: number;
}

export type RoofShape = "gable" | "hip" | "complex";

/** pitched = no flat part · part_flat = both · flat = the pitched part is under MIN_PITCHED_SQUARES */
export type RoofKind = "pitched" | "part_flat" | "flat";

/** Why a roof gets a free visit instead of a number. */
export type NoPriceReason = "low_confidence" | "flat_roof" | "unusual_size" | "unknown_material";

export interface PricedRoof {
  /** "firm" only when the site has a signed crew and the roof is conf 2 — see FIRM_PRICE_ENABLED */
  kind: "estimate" | "firm";
  materialId: string;
  conf: 1 | 2;
  /** Before HST. For "firm", low = high = mid. */
  low: number;
  mid: number;
  high: number;
  lowWithHst: number;
  midWithHst: number;
  highWithHst: number;
  hstRate: number;
  /** Half-width of the range as a fraction; 0 for a firm price */
  rangePct: number;
  shape: RoofShape;
  roofKind: RoofKind;
  minJobApplied: boolean;
  /**
   * How the number was built, for the "how it adds up" lines, the owner's email
   * and tests. waste / pitch / complexity / perSquare / orderedSquares describe
   * the pitched part (0 squares and neutral multipliers on a flat roof).
   */
  factors: {
    waste: number;
    pitch: number;
    storey: number;
    complexity: number;
    perSquare: number;
    orderedSquares: number;
    pitchedSquares: number;
    flatSquares: number;
    /** Flat membrane price per square; 0 when the roof has no flat part */
    flatPerSquare: number;
    /** Dollars before the minimum job */
    pitchedCost: number;
    flatCost: number;
  };
  /**
   * Part of the sloped roof in a second material, as typed by the person (the
   * survey cannot tell materials apart). Absent unless one was entered; then
   * factors.pitchedCost is both sloped portions together and factors.perSquare
   * is the main material's.
   */
  second?: { materialId: string; sqFt: number; squares: number; perSquare: number; cost: number };
}

export type PriceResult = PricedRoof | { kind: "none"; reason: NoPriceReason };

/* ── Rules that decide whether a roof is priced at all ─────────────── */

/** Shingles are not laid below 2/12; under that the surface is a flat roof. */
export const FLAT_PITCH12 = 2;
/** With less pitched roof than this, the roof is priced as flat membrane only. */
export const MIN_PITCHED_SQUARES = 1;
/** Stands in for a material id on a roof that is all flat membrane. */
export const FLAT_MATERIAL_ID = "flat";
/** Outside this a "house" is a shed or an apartment block; a person should look. */
export const MIN_SQUARES = 4;
export const MAX_SQUARES = 100;

/**
 * Pitched and flat squares of a roof. Records written before the flat part was
 * measured carry no flatSquares and count as all pitched. Under one square of
 * pitched roof is edge noise: the whole roof is then flat.
 */
export function splitRoof(roof: RoofInput): { pitched: number; flat: number; kind: RoofKind } {
  const squares = Number.isFinite(roof.squares) && roof.squares > 0 ? roof.squares : 0;
  const measured = typeof roof.flatSquares === "number" && Number.isFinite(roof.flatSquares) ? roof.flatSquares : 0;
  const flat = Math.min(Math.max(measured, 0), squares);
  if (!(flat > 0)) return { pitched: squares, flat: 0, kind: "pitched" };
  const pitched = squares - flat;
  if (pitched < MIN_PITCHED_SQUARES) return { pitched: 0, flat: squares, kind: "flat" };
  return { pitched, flat, kind: "part_flat" };
}

/** True when any of the roof is priced as flat membrane. */
export function hasFlatPart(roof: RoofInput): boolean {
  return splitRoof(roof).flat > 0;
}

/**
 * True when the pitch reads flat but the record has no measured flat part (an
 * older roof file): we cannot tell how much is membrane, so there is no price.
 */
export function isUnsplitFlatRoof(roof: RoofInput): boolean {
  return roof.pitch12 < FLAT_PITCH12 && !hasFlatPart(roof);
}

export function noPriceReason(roof: RoofInput): NoPriceReason | null {
  if (!(roof.conf >= 1)) return "low_confidence";
  if (!Number.isFinite(roof.squares) || roof.squares < MIN_SQUARES || roof.squares > MAX_SQUARES) return "unusual_size";
  if (!Number.isFinite(roof.pitch12) || isUnsplitFlatRoof(roof)) return "flat_roof";
  return null;
}

/* ── Multipliers ───────────────────────────────────────────────────── */

export function roofShape(facets: number, cfg: PricingConfig): RoofShape {
  if (facets >= cfg.complex_if_facets_at_least) return "complex";
  if (facets >= cfg.hip_if_facets_at_least) return "hip";
  return "gable";
}

/** Multiplier of the highest step whose threshold the value reaches (1 when none). */
function stepMultiplier(value: number, steps: { at: number; mult: number }[]): number {
  let mult = 1;
  let best = -Infinity;
  for (const step of steps) {
    if (value >= step.at && step.at >= best) {
      best = step.at;
      mult = step.mult;
    }
  }
  return mult;
}

export function pitchMultiplier(pitch12: number, cfg: PricingConfig): number {
  return stepMultiplier(pitch12, cfg.pitch_multiplier.map((s) => ({ at: s.min12, mult: s.mult })));
}

export function complexityMultiplier(facets: number, cfg: PricingConfig): number {
  return stepMultiplier(facets, cfg.complexity_multiplier.map((s) => ({ at: s.min_facets, mult: s.mult })));
}

/** Uses the listed height at or below the house's (2.5 storeys prices as 2). */
export function storeyMultiplier(storeys: number, cfg: PricingConfig): number {
  const steps = Object.entries(cfg.storey_multiplier).map(([k, mult]) => ({ at: Number(k) / 10, mult }));
  return stepMultiplier(storeys, steps);
}

/* ── The price ─────────────────────────────────────────────────────── */

const floorTo = (n: number, step: number) => Math.floor(n / step) * step;
const ceilTo = (n: number, step: number) => Math.ceil(n / step) * step;
const roundTo = (n: number, step: number) => Math.round(n / step) * step;

export interface PriceOptions {
  /** Pass FIRM_PRICE_ENABLED. A single firm price is shown only when this is true AND conf is 2. */
  firmEnabled: boolean;
}

/** Published spread of flat-membrane prices as a half-width: (high − low) / (2 × mid). */
export function flatSpread(cfg: PricingConfig): number {
  const p = cfg.flat?.per_square;
  return p && p.mid > 0 ? (p.high - p.low) / (2 * p.mid) : 0;
}

/**
 * Half-width of the shown range. No flat part: the confidence band. With a
 * flat part: the pitched dollars keep the confidence band, the flat dollars
 * take the published membrane spread, weighted by their share of the price,
 * and the result is never under range_pct.flat (see range_rule in the JSON).
 */
export function rangeFor(conf: 1 | 2, pitchedCost: number, flatCost: number, cfg: PricingConfig): number {
  const base = conf === 2 ? cfg.range_pct.conf2 : cfg.range_pct.conf1;
  if (!(flatCost > 0)) return base;
  const flatWeight = flatCost / (pitchedCost + flatCost);
  const blend = base * (1 - flatWeight) + flatSpread(cfg) * flatWeight;
  return Math.max(base, cfg.range_pct.flat ?? 0.2, blend);
}

export function priceRoof(roof: RoofInput, materialId: string, cfg: PricingConfig, opts: PriceOptions): PriceResult {
  return priceParts(roof, materialId, cfg, opts, null);
}

/** priceRoof, with an optional (already checked) second material on `second.sqFt` of the sloped part. */
function priceParts(
  roof: RoofInput, materialId: string, cfg: PricingConfig, opts: PriceOptions, second: { material: PricingMaterial; sqFt: number } | null
): PriceResult {
  const reason = noPriceReason(roof);
  if (reason) return { kind: "none", reason };

  const split = splitRoof(roof);
  // The material choice is for the pitched part; a roof that is all flat has none to choose
  const material = split.kind === "flat" ? null : cfg.materials.find((m) => m.id === materialId);
  if (split.kind !== "flat" && !material) return { kind: "none", reason: "unknown_material" };
  if (split.flat > 0 && !cfg.flat) return { kind: "none", reason: "flat_roof" };

  const storey = storeyMultiplier(roof.storeys, cfg);
  const shape = roofShape(roof.facets, cfg);
  const waste = material ? cfg.waste[shape] : 0;
  const pitch = material ? pitchMultiplier(roof.pitch12, cfg) : 1;
  const complexity = material ? complexityMultiplier(roof.facets, cfg) : 1;
  const perSquare = material ? material.per_square.mid : 0;
  const flatPerSquare = split.flat > 0 && cfg.flat ? cfg.flat.per_square.mid : 0;
  const orderedSquares = split.pitched * (1 + waste);

  // Each sloped portion: its own squares × (1 + waste) × its own price × the roof's pitch, storey and complexity
  const slopedCost = (squares: number, price: number) => squares * (1 + waste) * price * pitch * storey * complexity;
  const secondSquares = second ? second.sqFt / SQFT_PER_SQUARE : 0;
  const secondCost = second ? slopedCost(secondSquares, second.material.per_square.mid) : 0;
  const pitchedCost = second
    ? slopedCost(split.pitched - secondSquares, perSquare) + secondCost
    : orderedSquares * perSquare * pitch * storey * complexity;
  const flatCost = split.flat * flatPerSquare * storey;
  const raw = pitchedCost + flatCost;
  const minJobApplied = raw < cfg.min_job;
  const price = Math.max(raw, cfg.min_job);

  const conf: 1 | 2 = roof.conf >= 2 ? 2 : 1;
  // A roof with a flat part, or with an area the person typed, is never a single firm price
  const firm = opts.firmEnabled && conf === 2 && split.flat === 0 && !second;
  const rangePct = firm ? 0 : rangeFor(conf, pitchedCost, flatCost, cfg);

  // Round the ends outward so rounding never makes the range narrower than the rule
  const mid = roundTo(price, 10);
  const low = firm ? mid : floorTo(price * (1 - rangePct), 50);
  const high = firm ? mid : ceilTo(price * (1 + rangePct), 50);
  const tax = cfg.prices_include_hst ? 1 : 1 + cfg.hst;

  return {
    kind: firm ? "firm" : "estimate",
    materialId: material ? material.id : FLAT_MATERIAL_ID,
    conf,
    low,
    mid,
    high,
    lowWithHst: Math.round(low * tax),
    midWithHst: Math.round(mid * tax),
    highWithHst: Math.round(high * tax),
    hstRate: cfg.hst,
    rangePct,
    shape,
    roofKind: split.kind,
    minJobApplied,
    factors: {
      waste, pitch, storey, complexity, perSquare, orderedSquares,
      pitchedSquares: split.pitched, flatSquares: split.flat, flatPerSquare, pitchedCost, flatCost,
    },
    ...(second
      ? { second: { materialId: second.material.id, sqFt: second.sqFt, squares: secondSquares, perSquare: second.material.per_square.mid, cost: secondCost } }
      : {}),
  };
}

/**
 * One result per material in the config, in config order. A roof that is all
 * flat has no material to choose: one result, for the flat membrane.
 */
export function priceAllMaterials(roof: RoofInput, cfg: PricingConfig, opts: PriceOptions): { material: PricingMaterial; price: PriceResult }[] {
  if (splitRoof(roof).kind === "flat" && cfg.flat) {
    const material = { id: FLAT_MATERIAL_ID, label: cfg.flat.label, per_square: cfg.flat.per_square };
    return [{ material, price: priceRoof(roof, FLAT_MATERIAL_ID, cfg, opts) }];
  }
  return cfg.materials.map((material) => ({ material, price: priceRoof(roof, material.id, cfg, opts) }));
}

/* ── Square feet ───────────────────────────────────────────────────── */

export const SQFT_PER_SQUARE = 100;
export const SQFT_PER_M2 = 10.7639;

/**
 * The one rounding rule for areas people see: nearest 10 sq ft, or nearest
 * 1 sq ft for a part under 200 sq ft. (An area the person typed is a whole
 * number already and is shown as typed, with the rest of the sloped roof as
 * the exact difference, so the parts add up to the roof.)
 */
export function roundSqFt(sqFt: number): number {
  if (!Number.isFinite(sqFt) || sqFt <= 0) return 0;
  return sqFt < 200 ? Math.round(sqFt) : Math.round(sqFt / 10) * 10;
}

/** "1,900 sq ft" */
export function formatSqFt(sqFt: number): string {
  return `${roundSqFt(sqFt).toLocaleString("en-CA")} sq ft`;
}

/** Roofing squares → "1,900 sq ft" */
export function formatSquaresAsSqFt(squares: number): string {
  return formatSqFt(squares * SQFT_PER_SQUARE);
}

/** Square metres (the footprint in a roof record) → "1,770 sq ft" */
export function formatM2AsSqFt(m2: number): string {
  return formatSqFt(m2 * SQFT_PER_M2);
}

/** A price per roofing square as people read it: 610 → "$6.10 per sq ft" */
export function formatPerSqFt(perSquare: number): string {
  return `$${(perSquare / SQFT_PER_SQUARE).toFixed(2)} per sq ft`;
}

/**
 * The pricing file's notes quote extras per square ("about $325 per square").
 * Shown to people, they read per sq ft; the file itself is not changed.
 */
export function perSquareWordsToSqFt(text: string): string {
  return text.replace(/\$(\d[\d,]*)( more)? per square(?! f)/g, (_, amount: string, more: string | undefined) =>
    `$${(Number(amount.replace(/,/g, "")) / SQFT_PER_SQUARE).toFixed(2)}${more ?? ""} per sq ft`
  );
}

/* ── The quote, part by part ───────────────────────────────────────── */

/** Part of the sloped roof in another material: the person's own figure, in whole sq ft. */
export interface SecondMaterialInput {
  materialId: string;
  sqFt: number;
}

/** The main material always keeps at least this much of the sloped roof. */
export const MIN_MAIN_SQFT = MIN_PITCHED_SQUARES * SQFT_PER_SQUARE;

/** The most sq ft a second material can take on this roof; 0 when the roof has no room for one. */
export function maxSecondSqFt(roof: RoofInput): number {
  const split = splitRoof(roof);
  if (split.kind === "flat") return 0;
  return Math.max(0, Math.floor(Math.round(split.pitched * SQFT_PER_SQUARE) - MIN_MAIN_SQFT));
}

export type SecondMaterialError = "no_sloped_part" | "unknown_material" | "same_material" | "not_a_whole_number" | "too_small" | "too_large";

/** Why a second material cannot be priced as entered; null when it can. */
export function secondMaterialError(roof: RoofInput, materialId: string, second: SecondMaterialInput, cfg: PricingConfig): SecondMaterialError | null {
  const max = maxSecondSqFt(roof);
  if (max < 1) return "no_sloped_part";
  if (!cfg.materials.some((m) => m.id === second.materialId)) return "unknown_material";
  if (second.materialId === materialId) return "same_material";
  if (typeof second.sqFt !== "number" || !Number.isInteger(second.sqFt)) return "not_a_whole_number";
  if (second.sqFt < 1) return "too_small";
  if (second.sqFt > max) return "too_large";
  return null;
}

/** Reads what a person typed in the area box: "300", "1,200", "300 sq ft". NaN when it is not a whole number. */
export function parseSqFt(text: string): number {
  const t = text.trim().replace(/\s*(sq\.?\s*ft\.?|sf|square feet)$/i, "").replace(/(\d),(?=\d{3}\b)/g, "$1");
  return /^\d{1,7}$/.test(t) ? Number(t) : NaN;
}

/** The sentence shown under the area box when the entry is refused. */
export function secondMaterialErrorWords(error: SecondMaterialError, roof: RoofInput): string {
  const max = maxSecondSqFt(roof).toLocaleString("en-CA");
  switch (error) {
    case "no_sloped_part":
      return "This roof has too little sloped area to split between two materials.";
    case "unknown_material":
    case "same_material":
      return "Pick a second material that is different from the main one.";
    case "too_large":
      return `That is more than this roof allows. Enter a whole number from 1 to ${max} sq ft, so the main material keeps at least ${MIN_MAIN_SQFT} sq ft.`;
    default:
      return `Enter a whole number of square feet, from 1 to ${max}.`;
  }
}

export interface BreakdownLine {
  part: "sloped" | "sloped_second" | "flat";
  /** "Sloped part", "Sloped part, second material", "Flat part", … */
  label: string;
  /** A material id, or FLAT_MATERIAL_ID for the flat membrane */
  materialId: string;
  materialName: string;
  squares: number;
  /** Whole sq ft; the lines add up to totalSqFt */
  sqFt: number;
  /** Price per square of this line's material */
  perSquare: number;
  /** Dollars behind this line before rounding and before the minimum job */
  cost: number;
  /** This line's share of the total's low, mid and high, in $10 steps; they add up to the total exactly */
  low: number;
  mid: number;
  high: number;
}

export interface PriceBreakdown {
  /** The whole roof: the same object priceRoof returns when there is no second material */
  price: PricedRoof;
  lines: BreakdownLine[];
  totalSqFt: number;
}

export type BreakdownResult =
  | ({ kind: "priced" } & PriceBreakdown)
  | { kind: "none"; reason: NoPriceReason }
  | { kind: "invalid_second"; error: SecondMaterialError };

/** Splits `total` (a multiple of $10) across the weights in $10 steps, largest remainders first, so the shares add up to it. */
export function shareOut(total: number, weights: number[]): number[] {
  const sum = weights.reduce((a, b) => a + b, 0);
  if (!(sum > 0)) return weights.map((_, i) => (i === 0 ? total : 0));
  const units = Math.round(total / 10);
  const exact = weights.map((w) => (units * w) / sum);
  const out = exact.map(Math.floor);
  let left = units - out.reduce((a, b) => a + b, 0);
  const order = exact.map((x, i) => ({ i, frac: x - Math.floor(x) })).sort((a, b) => b.frac - a.frac || a.i - b.i);
  for (let k = 0; left > 0; k = (k + 1) % order.length, left--) out[order[k].i]++;
  return out.map((u) => u * 10);
}

/** The lines behind a priced roof: one per part, each with its area, material and share of the range. */
export function breakdownOf(p: PricedRoof, cfg: PricingConfig): PriceBreakdown {
  const f = p.factors;
  const sloped = f.flatSquares > 0 ? "Sloped part" : "Sloped roof";
  const nameOf = (id: string) => splitLabel(cfg.materials.find((m) => m.id === id)?.label ?? "Roofing").name;
  const rows: Omit<BreakdownLine, "low" | "mid" | "high">[] = [];
  const secondSqFt = p.second ? p.second.sqFt : 0;
  const pitchedSqFt = Math.round(f.pitchedSquares * SQFT_PER_SQUARE);
  if (f.pitchedSquares > 0) {
    rows.push({
      part: "sloped", label: p.second ? `${sloped}, main material` : sloped, materialId: p.materialId, materialName: nameOf(p.materialId),
      squares: f.pitchedSquares - (p.second?.squares ?? 0), sqFt: pitchedSqFt - secondSqFt, perSquare: f.perSquare, cost: f.pitchedCost - (p.second?.cost ?? 0),
    });
  }
  if (p.second) {
    rows.push({
      part: "sloped_second", label: `${sloped}, second material`, materialId: p.second.materialId, materialName: nameOf(p.second.materialId),
      squares: p.second.squares, sqFt: secondSqFt, perSquare: p.second.perSquare, cost: p.second.cost,
    });
  }
  if (f.flatSquares > 0) {
    rows.push({
      part: "flat", label: f.pitchedSquares > 0 ? "Flat part" : "Flat roof", materialId: FLAT_MATERIAL_ID, materialName: cfg.flat?.label ?? "Flat roof membrane",
      squares: f.flatSquares, sqFt: Math.round(f.flatSquares * SQFT_PER_SQUARE), perSquare: f.flatPerSquare, cost: f.flatCost,
    });
  }
  const weights = rows.map((r) => r.cost);
  const lows = shareOut(p.low, weights), mids = shareOut(p.mid, weights), highs = shareOut(p.high, weights);
  return {
    price: p,
    lines: rows.map((r, i) => ({ ...r, low: lows[i], mid: mids[i], high: highs[i] })),
    totalSqFt: rows.reduce((a, r) => a + r.sqFt, 0),
  };
}

/**
 * The quote for a roof, part by part. With no second material the total is
 * exactly priceRoof's. With one, the sloped roof is split: `second.sqFt` in the
 * second material and the rest in the main one, each priced by the pitched
 * formula on its own area (same waste, pitch, storey and complexity); the flat
 * part, the minimum job, the range rule and the rounding are unchanged.
 */
export function priceBreakdown(
  roof: RoofInput, materialId: string, cfg: PricingConfig, opts: PriceOptions, second?: SecondMaterialInput | null
): BreakdownResult {
  const base = priceRoof(roof, materialId, cfg, opts);
  if (base.kind === "none") return base;
  if (!second) return { kind: "priced", ...breakdownOf(base, cfg) };
  const error = secondMaterialError(roof, materialId, second, cfg);
  if (error) return { kind: "invalid_second", error };
  const material = cfg.materials.find((m) => m.id === second.materialId)!;
  const mixed = priceParts(roof, materialId, cfg, opts, { material, sqFt: second.sqFt });
  if (mixed.kind === "none") return mixed;
  return { kind: "priced", ...breakdownOf(mixed, cfg) };
}

/** "$9,800 – $14,700" for one line of the breakdown, or one number when the price is firm. */
export function formatLineRange(line: { low: number; high: number }): string {
  return line.low === line.high ? formatCad(line.low) : `${formatCad(line.low)} – ${formatCad(line.high)}`;
}

/* ── How it adds up ────────────────────────────────────────────────── */

/** "12.3" — roofing squares, only ever a small note beside the square feet */
export function formatSquares(squares: number): string {
  return squares.toFixed(1);
}

/** What the homeowner is told when part of the roof is flat. Empty for a roof with no flat part. */
export function flatSentence(p: PricedRoof): string {
  if (p.roofKind === "part_flat") {
    return `Part of this roof is flat (${formatSquaresAsSqFt(p.factors.flatSquares)}). Flat sections are priced as membrane roofing and vary more, so this range is wider.`;
  }
  if (p.roofKind === "flat") {
    return `This roof is flat (${formatSquaresAsSqFt(p.factors.flatSquares)}). Flat roofs are priced as membrane roofing and vary more, so this range is wider.`;
  }
  return "";
}

/** The sum behind the middle of the estimate, one line per part of the roof, in square feet. */
export function explainPrice(p: PricedRoof, cfg: PricingConfig): string[] {
  const f = p.factors;
  const { lines } = breakdownOf(p, cfg);
  const out: string[] = [];
  const storeys = f.storey !== 1 ? ` × ${f.storey} for height` : "";
  for (const line of lines) {
    const label = lines.length > 1 ? `${line.label}: ` : "";
    const area = `${line.sqFt.toLocaleString("en-CA")} sq ft`;
    if (line.part === "flat") {
      out.push(
        `${label}${area} × ${formatPerSqFt(line.perSquare)} for ${line.materialName.toLowerCase()}` +
          `${storeys} = ${formatCad(roundTo(line.cost, 10))}. No waste or pitch allowance on flat roofing.`
      );
    } else {
      out.push(
        `${label}${area} + ${Math.round(f.waste * 100)}% waste for a ${p.shape} roof` +
          ` = ${formatSqFt(line.squares * (1 + f.waste) * SQFT_PER_SQUARE)} to order × ${formatPerSqFt(line.perSquare)} for ${line.materialName.toLowerCase()}` +
          `${f.pitch !== 1 ? ` × ${f.pitch} for pitch` : ""}${storeys}${f.complexity !== 1 ? ` × ${f.complexity} for a cut-up roof` : ""}` +
          ` = ${formatCad(roundTo(line.cost, 10))}`
      );
    }
  }
  if (p.minJobApplied) out.push(`Held at the minimum job price of ${formatCad(cfg.min_job)}.`);
  return out;
}

/* ── Words ─────────────────────────────────────────────────────────── */

/** "$12,900" */
export function formatCad(amount: number): string {
  return `$${Math.round(amount).toLocaleString("en-CA")}`;
}

/** "$12,900 – $15,750" for an estimate, "$14,310" for a firm price. */
export function formatPrice(p: PricedRoof, withHst = false): string {
  const low = withHst ? p.lowWithHst : p.low;
  const high = withHst ? p.highWithHst : p.high;
  const mid = withHst ? p.midWithHst : p.mid;
  return p.kind === "firm" ? formatCad(mid) : `${formatCad(low)} – ${formatCad(high)}`;
}

/** "5/12" — roofers speak in whole numbers of rise per 12. */
export function formatPitch(pitch12: number): string {
  return pitch12 < FLAT_PITCH12 ? "Flat" : `${Math.round(pitch12)}/12`;
}

export function describePitch(pitch12: number): string {
  if (pitch12 < FLAT_PITCH12) return "flat or nearly flat";
  if (pitch12 < 4) return "low slope";
  if (pitch12 < 7) return "moderate slope";
  if (pitch12 < 9) return "steep";
  return "very steep";
}

export function formatStoreys(storeys: number): string {
  if (storeys === 1) return "1 storey";
  if (storeys === 1.5) return "1½ storeys";
  return `${storeys} storeys`;
}

/** "Architectural asphalt shingles (30-year)" → name plus the bracketed note, if any. */
export function splitLabel(label: string): { name: string; note: string } {
  const m = label.match(/^(.*?)\s*\((.*)\)\s*$/);
  return m ? { name: m[1], note: m[2] } : { name: label, note: "" };
}
