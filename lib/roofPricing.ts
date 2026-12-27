/**
 * Roof price from a measured roof. Pure functions, no imports: the numbers
 * come in as a PricingConfig (lib/roofPricing.json, written by the pricing
 * research — see its "sources") so they can be changed without touching code
 * and tested under `node --test`.
 *
 *   price = squares × (1 + waste) × per_square × pitch × storey × complexity
 *           (never below min_job), shown as price × (1 ± range_pct), HST on top.
 *
 * `per_square` is a price per ORDERED square (measured area plus waste), so the
 * waste step must not be skipped.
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
  /** Half-width of the shown range, by measurement confidence */
  range_pct: { conf2: number; conf1: number };
  could_change: string[];
}

export interface RoofInput {
  /** Sloped area in roofing squares (1 square = 100 sq ft) */
  squares: number;
  /** Dominant pitch, rise per 12 */
  pitch12: number;
  facets: number;
  /** 1, 1.5, 2 or 3 */
  storeys: number;
  /** 0 low, 1 medium, 2 high */
  conf: number;
  /** Share of the roof under 10 degrees, 0..1, when the survey export carries it */
  flatShare?: number;
}

export type RoofShape = "gable" | "hip" | "complex";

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
  minJobApplied: boolean;
  /** How the number was built, for the owner's email and for tests */
  factors: { waste: number; pitch: number; storey: number; complexity: number; perSquare: number; orderedSquares: number };
}

export type PriceResult = PricedRoof | { kind: "none"; reason: NoPriceReason };

/* ── Rules that decide whether a roof is priced at all ─────────────── */

/** Shingles are not laid below 2/12; under that the dominant surface is a flat roof. */
export const FLAT_PITCH12 = 2;
/** A quarter or more of the roof flat: the flat part needs its own measure-up. */
export const FLAT_SHARE_NO_PRICE = 0.25;
/** Outside this a "house" is a shed or an apartment block; a person should look. */
export const MIN_SQUARES = 4;
export const MAX_SQUARES = 100;

/** True when the roof is flat or has a large flat part, so it cannot be priced as shingles. */
export function isFlatRoof(roof: RoofInput): boolean {
  return roof.pitch12 < FLAT_PITCH12 || (roof.flatShare ?? 0) >= FLAT_SHARE_NO_PRICE;
}

export function noPriceReason(roof: RoofInput): NoPriceReason | null {
  if (!(roof.conf >= 1)) return "low_confidence";
  if (!Number.isFinite(roof.squares) || roof.squares < MIN_SQUARES || roof.squares > MAX_SQUARES) return "unusual_size";
  if (!Number.isFinite(roof.pitch12) || isFlatRoof(roof)) return "flat_roof";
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

export function priceRoof(roof: RoofInput, materialId: string, cfg: PricingConfig, opts: PriceOptions): PriceResult {
  const reason = noPriceReason(roof);
  if (reason) return { kind: "none", reason };

  const material = cfg.materials.find((m) => m.id === materialId);
  if (!material) return { kind: "none", reason: "unknown_material" };

  const shape = roofShape(roof.facets, cfg);
  const waste = cfg.waste[shape];
  const pitch = pitchMultiplier(roof.pitch12, cfg);
  const storey = storeyMultiplier(roof.storeys, cfg);
  const complexity = complexityMultiplier(roof.facets, cfg);
  const orderedSquares = roof.squares * (1 + waste);

  const raw = orderedSquares * material.per_square.mid * pitch * storey * complexity;
  const minJobApplied = raw < cfg.min_job;
  const price = Math.max(raw, cfg.min_job);

  const conf: 1 | 2 = roof.conf >= 2 ? 2 : 1;
  const firm = opts.firmEnabled && conf === 2;
  const rangePct = firm ? 0 : conf === 2 ? cfg.range_pct.conf2 : cfg.range_pct.conf1;

  // Round the ends outward so rounding never makes the range narrower than the rule
  const mid = roundTo(price, 10);
  const low = firm ? mid : floorTo(price * (1 - rangePct), 50);
  const high = firm ? mid : ceilTo(price * (1 + rangePct), 50);
  const tax = cfg.prices_include_hst ? 1 : 1 + cfg.hst;

  return {
    kind: firm ? "firm" : "estimate",
    materialId: material.id,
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
    minJobApplied,
    factors: { waste, pitch, storey, complexity, perSquare: material.per_square.mid, orderedSquares },
  };
}

/** One result per material in the config, in config order. */
export function priceAllMaterials(roof: RoofInput, cfg: PricingConfig, opts: PriceOptions): { material: PricingMaterial; price: PriceResult }[] {
  return cfg.materials.map((material) => ({ material, price: priceRoof(roof, material.id, cfg, opts) }));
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
