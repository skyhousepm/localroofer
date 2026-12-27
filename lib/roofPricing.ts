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

  const pitchedCost = orderedSquares * perSquare * pitch * storey * complexity;
  const flatCost = split.flat * flatPerSquare * storey;
  const raw = pitchedCost + flatCost;
  const minJobApplied = raw < cfg.min_job;
  const price = Math.max(raw, cfg.min_job);

  const conf: 1 | 2 = roof.conf >= 2 ? 2 : 1;
  // A roof with a flat part is never a single firm price
  const firm = opts.firmEnabled && conf === 2 && split.flat === 0;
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

/* ── How it adds up ────────────────────────────────────────────────── */

/** "12.3" — squares as shown everywhere */
export function formatSquares(squares: number): string {
  return squares.toFixed(1);
}

/** What the homeowner is told when part of the roof is flat. Empty for a roof with no flat part. */
export function flatSentence(p: PricedRoof): string {
  if (p.roofKind === "part_flat") {
    return `Part of this roof is flat (${formatSquares(p.factors.flatSquares)} squares). Flat sections are priced as membrane roofing and vary more, so this range is wider.`;
  }
  if (p.roofKind === "flat") {
    return `This roof is flat (${formatSquares(p.factors.flatSquares)} squares). Flat roofs are priced as membrane roofing and vary more, so this range is wider.`;
  }
  return "";
}

/** The sum behind the middle of the estimate, one line per part of the roof. */
export function explainPrice(p: PricedRoof, cfg: PricingConfig): string[] {
  const f = p.factors;
  const lines: string[] = [];
  const storeys = f.storey !== 1 ? ` × ${f.storey} for height` : "";
  if (f.pitchedSquares > 0) {
    const material = cfg.materials.find((m) => m.id === p.materialId);
    const name = material ? splitLabel(material.label).name.toLowerCase() : "roofing";
    lines.push(
      `${p.roofKind === "part_flat" ? "Sloped part: " : ""}${formatSquares(f.pitchedSquares)} squares + ${Math.round(f.waste * 100)}% waste for a ${p.shape} roof` +
        ` = ${formatSquares(f.orderedSquares)} squares to order × ${formatCad(f.perSquare)} a square for ${name}` +
        `${f.pitch !== 1 ? ` × ${f.pitch} for pitch` : ""}${storeys}${f.complexity !== 1 ? ` × ${f.complexity} for a cut-up roof` : ""}` +
        ` = ${formatCad(roundTo(f.pitchedCost, 10))}`
    );
  }
  if (f.flatSquares > 0) {
    lines.push(
      `${p.roofKind === "part_flat" ? "Flat part: " : ""}${formatSquares(f.flatSquares)} squares × ${formatCad(f.flatPerSquare)} a square for ${(cfg.flat?.label ?? "flat roof membrane").toLowerCase()}` +
        `${storeys} = ${formatCad(roundTo(f.flatCost, 10))}. No waste or pitch allowance on flat roofing.`
    );
  }
  if (p.minJobApplied) lines.push(`Held at the minimum job price of ${formatCad(cfg.min_job)}.`);
  return lines;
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
