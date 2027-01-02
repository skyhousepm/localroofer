/**
 * Roof lookup: turns what a homeowner types ("217 airdrie road", "37 Kilgreggan
 * Crescent, Toronto") into the measured roof for that house, read from the
 * static shards under /roofs (format: job 1 data contract).
 *
 *   meta.json            { shards, coverage, flights, ... }
 *   streets/{p}.json     [[display, city, key, shard, communities?], ...]   p = first two characters of key
 *   h/{shard}.json       { key: { NUMBER: [sq10, pitch12x10, facets, storeysx10, conf, plan_m2, outline?, flat10?, postal?] } }
 *
 * Records come with 6, 7 or 8 numeric items: the outline and the flat part are optional,
 * and the 7th item is 0 when a record has a flat part but no outline. A record may end
 * with one string, "M1P4M5" or "M1P4M5|Scarborough": the postal code and, where meta.json
 * "places" does not already give it for the first half of the code, the community.
 * The same number on the same street in a second place is stored as "NUMBER~2".
 *
 * This file has no imports on purpose: the same code runs in the browser, on
 * the server and under `node --test`. Reading files is injected as `fetchJson`.
 */

/* ── Types ─────────────────────────────────────────────────────────── */

/** 2 = two survey flights agree and the roof is clean, 1 = usable, 0 = do not price. */
export type Conf = 0 | 1 | 2;

export interface RoofMeta {
  version: number;
  generated: string;
  houses: number;
  streets: number;
  shards: number;
  coverage: string;
  flights: string[];
  note?: string;
  /** How many houses take their published size from each survey year: { "2019": 45725, "2023": 383557 } */
  houses_by_survey_year?: Record<string, number>;
  /**
   * Towns whose public address points are spaced along the street instead of placed on each house,
   * so an address there can be tied to the roof next door. The file only prices such an address
   * when the roofs on either side are the same size.
   */
  approx_towns?: string[];
  /** Community for the first half of a postal code, where it is not the town itself: { "M1P": "Scarborough" } */
  places?: Record<string, string>;
}

/** True when the address sits in a town whose public address points are only approximate. */
export function addressIsApproximate(meta: Pick<RoofMeta, "approx_towns"> | null | undefined, city: string): boolean {
  return !!city && !!meta?.approx_towns?.includes(city);
}

export interface Street {
  /** "Airdrie Rd" */
  display: string;
  /** "Toronto" — may be empty when unknown */
  city: string;
  /** "airdrierd|toronto" */
  key: string;
  shard: number;
  /** Set when this street name exists in two or more separate places in the town: ["Etobicoke", "Old Toronto"] */
  communities?: string[];
}

export interface Roof {
  /** Whole roof surface in roofing squares, pitched and flat parts together (1 square = 100 sq ft) */
  squares: number;
  /** Pitch of the pitched part as rise per 12 of run (5 = 5/12) */
  pitch12: number;
  facets: number;
  /** 1, 1.5, 2 or 3 */
  storeys: number;
  conf: Conf;
  /** Building footprint in square metres */
  planM2: number;
  /** Footprint outline in decimetres from the centroid, when exported */
  outline?: number[];
  /** Flat part of the roof (under 10 degrees) in roofing squares; absent when the roof has none or the record predates it */
  flatSquares?: number;
}

export interface House {
  /** Civic number as stored: "217", "12A" */
  number: string;
  street: Street;
  /** "217 Airdrie Rd, Toronto", with the community and postal code when the data has them: "17 Cora Cres, Toronto (Scarborough) M1P 4M5" */
  address: string;
  roof: Roof;
  /** Postal code without the space ("M1P4M5"), when the data has it */
  postal?: string;
  /** Community inside the town ("Scarborough"), when the data names one */
  community?: string;
  /** Centre of the building footprint, [easting, northing] in metres, UTM 17N (EPSG:2958); exported for Toronto, for the air photo */
  at?: [number, number];
}

/** City of Toronto air photo service (open data), newest flight. */
export const TORONTO_PHOTO = { year: 2025, url: "https://gis.toronto.ca/arcgis/rest/services/basemap/cot_ortho_2025_color_8cm/MapServer/export" };

/**
 * The air photo around a house: a square of `half` metres each way from the footprint centre,
 * sized so the whole outline fits with room around it. Null when the house has no position.
 */
export function airPhoto(house: House, px = 640): { src: string; half: number; year: number } | null {
  if (!house.at) return null;
  const o = house.roof.outline ?? [];
  let reach = Math.sqrt(Math.max(house.roof.planM2, 40)) * 0.75;
  for (let i = 0; i + 1 < o.length; i += 2) reach = Math.max(reach, Math.abs(o[i]) / 10, Math.abs(o[i + 1]) / 10);
  const half = Math.min(60, Math.max(14, Math.ceil(reach * 1.5)));
  const [x, y] = house.at;
  const q = `bbox=${x - half},${y - half},${x + half},${y + half}&bboxSR=2958&imageSR=2958&size=${px},${px}&format=jpg&f=image`;
  return { src: `${TORONTO_PHOTO.url}?${q}`, half, year: TORONTO_PHOTO.year };
}

export interface Suggestion {
  /** Text for the list: a full address when the house exists, else the street */
  label: string;
  street: Street;
  /** The measured house, or null when only the street matched */
  house: House | null;
  /** True when the street type the person typed did not match and we guessed from the name */
  approx: boolean;
  /** A second line for the list: where a street name that exists twice is ("In Etobicoke and Old Toronto") */
  note?: string;
}

export type FindResult =
  | { status: "found"; house: House }
  /**
   * Several measured houses fit what was typed — ask which one.
   * reason "places": the same address exists in two places. reason "postal": a postal code was typed
   * and no house at that number and street has it (`postal` is the code as typed, formatted).
   */
  | { status: "choose"; options: Suggestion[]; reason?: "places" | "postal"; postal?: string }
  /** We know the street but no house number was typed */
  | { status: "no_number"; street: Street }
  /** The street is measured, this number on it is not */
  | { status: "number_not_measured"; street: Street; number: string; nearby: House[] }
  /** Nothing we have measured matches this street */
  | { status: "street_not_measured" }
  | { status: "empty" };

/** Reads one JSON file below the roofs folder; resolves null when the file does not exist. */
export type FetchJson = (path: string) => Promise<unknown | null>;

/* ── Shard rule ────────────────────────────────────────────────────── */

/** FNV-1a 32-bit hash of the string's UTF-8 bytes. */
export function fnv1a(text: string): number {
  let h = 2166136261;
  const bytes = new TextEncoder().encode(text);
  for (let i = 0; i < bytes.length; i++) {
    h ^= bytes[i];
    h = Math.imul(h, 16777619) >>> 0;
  }
  return h >>> 0;
}

export function shardFor(key: string, shards: number): number {
  return fnv1a(key) % shards;
}

function alnum(text: string): string {
  return text.toLowerCase().replace(/[^a-z0-9]/g, "");
}

/** Street key as the pipeline builds it: "Airdrie Rd" + "Toronto" → "airdrierd|toronto". */
export function streetKey(street: string, city: string): string {
  return `${alnum(street)}|${alnum(city)}`;
}

/* ── Street words that mean the same thing ─────────────────────────── */

/**
 * Each group is one word written several ways; the first entry is the form we
 * compare on. Both the typed address and the stored street name go through the
 * same table, so it does not matter which spelling the data uses.
 */
const WORD_GROUPS: string[][] = [
  ["rd", "road"],
  ["st", "street", "str", "saint"],
  ["ste", "sainte"],
  ["ave", "avenue", "av"],
  ["cres", "crescent", "cr", "cresc", "crs"],
  ["dr", "drive", "drv"],
  ["blvd", "boulevard", "boul", "blv"],
  ["crt", "court", "ct"],
  ["pl", "place"],
  ["ln", "lane"],
  ["trl", "trail"],
  ["terr", "terrace", "ter"],
  ["cir", "circle", "circ"],
  ["sq", "square"],
  ["pkwy", "parkway", "pky"],
  ["hwy", "highway"],
  ["gdns", "gardens"],
  ["hts", "heights"],
  ["grv", "grove"],
  ["gt", "gate"],
  ["pk", "park"],
  ["ptwy", "pathway"],
  ["sdrd", "sideroad"],
  ["mt", "mount"],
  ["n", "north"],
  ["s", "south"],
  ["e", "east"],
  ["w", "west"],
  ["ne", "northeast"],
  ["nw", "northwest"],
  ["se", "southeast"],
  ["sw", "southwest"],
];

const CANON = new Map<string, string>();
const VARIANTS = new Map<string, string[]>();
for (const group of WORD_GROUPS) {
  for (const word of group) {
    CANON.set(word, group[0]);
    VARIANTS.set(word, group);
  }
}

function canonToken(token: string): string {
  return CANON.get(token) ?? token;
}

/** Lowercase, strip accents and punctuation, split into words. */
function words(text: string): string[] {
  return text
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/['’`.]/g, "")
    .split(/[^a-z0-9]+/)
    .filter(Boolean);
}

/* ── Reading what was typed ────────────────────────────────────────── */

export interface ParsedAddress {
  /** Civic number, uppercase ("217", "12A"), or null when none was typed */
  number: string | null;
  /** Street words as typed (lowercase), possibly followed by city / province / postal code */
  tokens: string[];
  /** Words after the first comma — usually the city */
  tail: string[];
}

const UNIT_WORD = "(?:unit|apt|apartment|suite)";

/** "M1P4M5" → "M1P 4M5"; a first half alone stays as it is. */
export function formatPostal(postal: string): string {
  const p = postal.toUpperCase().replace(/[^A-Z0-9]/g, "");
  return p.length > 3 ? `${p.slice(0, 3)} ${p.slice(3)}` : p;
}

/**
 * Take a postal code out of typed text, wherever it is: "17 Cora Cres M1P 4M5",
 * "17 cora cres, toronto, m1p4m5". Returns the text without it and the code in
 * capitals without the space. A first half alone ("M1P") counts, and so does a code
 * still being typed at the end of the text ("M1P 4M"). Ontario codes start with K, L, M, N or P.
 */
export function extractPostal(input: string): { text: string; postal: string } {
  const edge = "(^|[\\s,])";
  const patterns = [
    new RegExp(`${edge}([klmnp]\\d[a-z])[\\s-]?(\\d[a-z]\\d)(?=$|[\\s,.])`, "i"),
    new RegExp(`${edge}([klmnp]\\d[a-z])[\\s-]?(\\d[a-z]?)(?=[\\s,.]*$)`, "i"),
    new RegExp(`${edge}([klmnp]\\d[a-z])()(?=$|[\\s,.])`, "i"),
  ];
  for (const pattern of patterns) {
    const m = input.match(pattern);
    if (!m || m.index === undefined) continue;
    const text = (input.slice(0, m.index) + m[1] + input.slice(m.index + m[0].length)).replace(/\s+,/g, ",").replace(/,\s*,/g, ",").replace(/[\s,]+$/, "");
    // A postal code alone is not an address; leave it for the street search to say so
    if (!/[a-z0-9]/i.test(text)) continue;
    return { text, postal: (m[2] + m[3]).toUpperCase() };
  }
  return { text: input, postal: "" };
}

/**
 * Split typed text into civic number and street words. Returns the readings
 * worth trying, most likely first — "12 a main st" could be 12A Main St or
 * 12 "A Main St".
 */
export function parseAddress(input: string): ParsedAddress[] {
  const parts = input
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/['’`.]/g, "")
    .split(",")
    .map((p) => p.replace(/[^a-z0-9#/-]+/g, " ").trim())
    .filter(Boolean);

  // "Unit 3, 217 Airdrie Rd" — the unit is not part of the street address
  if (parts.length > 1 && new RegExp(`^(?:${UNIT_WORD}\\s*#?|#)\\s*[a-z0-9]+$`).test(parts[0])) parts.shift();
  if (parts.length === 0) return [];

  const head = parts[0]
    .replace(new RegExp(`^(?:${UNIT_WORD}\\s*#?|#)\\s*[a-z0-9]+\\s+(?=\\d)`), "")
    .replace(/^#\s*/, "");
  const tail = words(parts.slice(1).join(" "));
  const out: ParsedAddress[] = [];

  // Leading number: "217", "12a", "12 a", "12-a", "3-217" (unit 3, number 217), "45 1/2"
  const lead = head.match(/^(?:\d+[a-z]?\s*-\s*)?0*(\d+)(?:\s*-?\s*([a-z])(?![a-z0-9]))?(?:\s+1\/2)?\s*(.*)$/);
  if (lead) {
    const [, digits, letter, rest] = lead;
    if (letter) {
      out.push({ number: `${digits}${letter.toUpperCase()}`, tokens: words(rest), tail });
      out.push({ number: digits, tokens: words(`${letter} ${rest}`), tail });
    } else {
      out.push({ number: digits, tokens: words(rest), tail });
    }
    return out;
  }

  // Street first, number last: "Airdrie Rd 217"
  const trail = head.match(/^(.*[a-z].*?)\s+0*(\d+)([a-z])?$/);
  if (trail) out.push({ number: `${trail[2]}${(trail[3] ?? "").toUpperCase()}`, tokens: words(trail[1]), tail });

  out.push({ number: null, tokens: words(head), tail });
  return out;
}

/** The two-character street file(s) that could hold what was typed. */
export function streetFilePrefixes(tokens: string[]): string[] {
  if (tokens.length === 0) return [];
  const rest = tokens.slice(1).join("");
  const firsts = VARIANTS.get(tokens[0]) ?? [tokens[0]];
  const out = new Set<string>();
  for (const first of [tokens[0], ...firsts]) {
    const joined = first + rest;
    if (joined.length >= 2) out.add(joined.slice(0, 2));
    else if (joined.length === 1) out.add(`${joined}_`);
  }
  return Array.from(out);
}

/* ── Matching typed words against a stored street ──────────────────── */

type Tier = 0 | 1 | 2 | 3;

interface StreetHit {
  street: Street;
  /** 0 street and city both match · 1 street matches exactly · 2 street matches, extra words unexplained · 3 still being typed */
  tier: Tier;
  approx: boolean;
}

/** Forms the last (possibly unfinished) word could stand for: "roa" → "rd". */
function lastWordForms(token: string): string[] {
  const forms = new Set<string>([canonToken(token)]);
  VARIANTS.forEach((group, word) => {
    if (word.startsWith(token)) forms.add(group[0]);
  });
  return Array.from(forms);
}

/**
 * Place names people write on their mail that sit inside a city we hold, so
 * "12 Elm St, Etobicoke" is read as Toronto. Keys are the city in lowercase letters only.
 */
const CITY_ALIASES: Record<string, string[]> = {
  toronto: ["etobicoke", "scarborough", "north york", "east york", "york"],
  vaughan: ["woodbridge", "maple", "thornhill", "concord", "kleinburg"],
  markham: ["unionville", "thornhill"],
  mississauga: ["streetsville", "port credit", "meadowvale", "clarkson", "malton"],
  haltonhills: ["georgetown", "acton"],
  caledon: ["bolton"],
  whitchurchstouffville: ["stouffville"],
};

function matchStreet(street: Street, tokens: string[], tail: string[]): Tier | null {
  if (tokens.length === 0) return null;
  const target = words(street.display).map(canonToken).join("");
  if (!target) return null;
  const typed = tokens.map(canonToken);
  const city = words(street.city).map(canonToken).join("");

  // Whole street name typed, ending on a word boundary
  let acc = "";
  for (let k = 0; k < typed.length; k++) {
    acc += typed[k];
    if (acc.length > target.length) break;
    if (acc === target) {
      const extra = typed.slice(k + 1).concat(tail.map(canonToken)).join("");
      if (!extra) return 1;
      if (city && (extra.startsWith(city) || city.startsWith(extra))) return 0;
      const aliases = (CITY_ALIASES[alnum(street.city)] ?? []).map((alias) => words(alias).map(canonToken).join(""));
      if (aliases.some((alias) => extra.startsWith(alias))) return 0;
      return 2;
    }
  }

  // Still typing: everything so far is the start of the street name
  if (tail.length === 0) {
    const before = typed.slice(0, -1).join("");
    for (const form of lastWordForms(tokens[tokens.length - 1])) {
      if (target.startsWith(before + form)) return 3;
    }
  }
  return null;
}

function toStreet(row: unknown): Street | null {
  if (!Array.isArray(row) || typeof row[0] !== "string" || typeof row[2] !== "string") return null;
  return {
    display: row[0],
    city: typeof row[1] === "string" ? row[1] : "",
    key: row[2],
    shard: Number(row[3]),
    ...(Array.isArray(row[4]) && row[4].length > 1 ? { communities: row[4].filter((c) => typeof c === "string") as string[] } : {}),
  };
}

/** The string that may end a record: "M1P4M5", "M1P4M5|Scarborough", "M1P4M5|" (no community) or "|Community". */
function toPlace(row: unknown, places: Record<string, string> | undefined): { postal: string; community: string; at?: [number, number] } {
  const whole = Array.isArray(row) ? row[row.length - 1] : null;
  if (typeof whole !== "string") return { postal: "", community: "" };
  // "...@X,Y": the footprint centre, metres east of 500000 and north of 4700000 in UTM 17N (EPSG:2958)
  const cut = whole.lastIndexOf("@");
  const xy = cut < 0 ? [] : whole.slice(cut + 1).split(",").map(Number);
  const at = xy.length === 2 && xy.every(Number.isFinite) ? ([xy[0] + 500000, xy[1] + 4700000] as [number, number]) : undefined;
  const last = cut < 0 ? whole : whole.slice(0, cut);
  if (at) return { ...toPlace([last], places), at };
  const bar = last.indexOf("|");
  const postal = (bar < 0 ? last : last.slice(0, bar)).toUpperCase();
  const community = bar < 0 ? places?.[postal.slice(0, 3)] ?? "" : last.slice(bar + 1);
  return { postal, community };
}

function toRoof(row: unknown): Roof | null {
  if (!Array.isArray(row) || row.length < 6) return null;
  const [sq10, pitch12x10, facets, storeysx10, conf, planM2, outline, flat10] = row as number[];
  if (![sq10, pitch12x10, facets, storeysx10, conf].every((n) => typeof n === "number" && Number.isFinite(n))) return null;
  // The flat part can never be more than the roof
  const flat = typeof flat10 === "number" && Number.isFinite(flat10) && flat10 > 0 ? Math.min(flat10, sq10) / 10 : 0;
  return {
    squares: sq10 / 10,
    pitch12: pitch12x10 / 10,
    facets,
    storeys: storeysx10 / 10,
    conf: conf >= 2 ? 2 : conf >= 1 ? 1 : 0,
    planM2: Number(planM2) || 0,
    ...(Array.isArray(outline) ? { outline: outline as unknown as number[] } : {}),
    ...(flat > 0 ? { flatSquares: flat } : {}),
  };
}

export function formatAddress(number: string, street: Street, postal = "", community = ""): string {
  const where = community && community !== street.city ? (street.city ? ` (${community})` : `, ${community}`) : "";
  return `${number} ${street.display}${street.city ? `, ${street.city}` : ""}${where}${postal ? ` ${formatPostal(postal)}` : ""}`;
}

/** "In Etobicoke and Old Toronto" */
function communitiesNote(street: Street): string | undefined {
  const c = street.communities;
  if (!c || c.length < 2) return undefined;
  return `In ${c.slice(0, -1).join(", ")} and ${c[c.length - 1]}`;
}

function streetLabel(street: Street): string {
  return `${street.display}${street.city ? `, ${street.city}` : ""}`;
}

/** Civic numbers in street order: 2, 10, 10A, 12. */
function compareNumbers(a: string, b: string): number {
  return parseInt(a, 10) - parseInt(b, 10) || a.localeCompare(b);
}

/* ── The lookup ────────────────────────────────────────────────────── */

export function createRoofLookup(fetchJson: FetchJson, knownMeta?: RoofMeta | null) {
  const cache = new Map<string, Promise<unknown | null>>();

  function load(path: string): Promise<unknown | null> {
    let hit = cache.get(path);
    if (!hit) {
      hit = fetchJson(path);
      cache.set(path, hit);
      // A failed download should be retried next time, not remembered
      hit.catch(() => cache.delete(path));
    }
    return hit;
  }

  async function meta(): Promise<RoofMeta | null> {
    if (knownMeta) return knownMeta;
    const m = (await load("meta.json")) as RoofMeta | null;
    return m && Number.isInteger(m.shards) && m.shards > 0 ? m : null;
  }

  async function streetsFor(tokens: string[]): Promise<Street[]> {
    const files = await Promise.all(streetFilePrefixes(tokens).map((p) => load(`streets/${p}.json`)));
    const out: Street[] = [];
    for (const file of files) {
      if (!Array.isArray(file)) continue;
      for (const row of file) {
        const street = toStreet(row);
        if (street) out.push(street);
      }
    }
    return out;
  }

  /**
   * Every measured house on a street, keyed by civic number. One number holds one house,
   * or two when the same address exists in two places ("10" and "10~2" in the file).
   */
  async function housesOn(street: Street): Promise<Map<string, House[]>> {
    const m = await meta();
    // Trust the shard rule over the copy in the street file, in case they ever differ
    const shard = m ? shardFor(street.key, m.shards) : street.shard;
    const file = (await load(`h/${shard}.json`)) as Record<string, Record<string, unknown>> | null;
    const out = new Map<string, House[]>();
    const rows = file?.[street.key];
    if (!rows || typeof rows !== "object") return out;
    for (const [number, row] of Object.entries(rows)) {
      const roof = toRoof(row);
      if (!roof) continue;
      const n = number.toUpperCase().replace(/~\d+$/, "");
      const { postal, community, at } = toPlace(row, m?.places);
      const house: House = {
        number: n,
        street,
        address: formatAddress(n, street, postal, community),
        roof,
        ...(postal ? { postal } : {}),
        ...(community ? { community } : {}),
        ...(at ? { at } : {}),
      };
      const list = out.get(n);
      if (list) list.push(house);
      else out.set(n, [house]);
    }
    return out;
  }

  /** Of these houses, the ones a typed postal code (or its start) fits; all of them when none was typed. */
  function withPostal<T>(items: T[], houseOf: (item: T) => House, postal: string): T[] {
    return postal ? items.filter((item) => (houseOf(item).postal ?? "").startsWith(postal)) : items;
  }

  async function matchStreets(parsed: ParsedAddress): Promise<StreetHit[]> {
    const rank = (hits: StreetHit[]) =>
      hits.sort((a, b) => a.tier - b.tier || a.street.display.localeCompare(b.street.display) || a.street.city.localeCompare(b.street.city));

    const hits: StreetHit[] = [];
    for (const street of await streetsFor(parsed.tokens)) {
      const tier = matchStreet(street, parsed.tokens, parsed.tail);
      if (tier !== null) hits.push({ street, tier, approx: false });
    }
    if (hits.length > 0) return rank(hits);

    // Nothing fits as typed. "Airdrie Ave" when we hold "Airdrie Rd": drop the
    // street-type and direction words and offer what matches the name alone.
    let cut = parsed.tokens.length;
    while (cut > 1 && CANON.has(parsed.tokens[cut - 1])) cut--;
    if (cut === parsed.tokens.length) return [];
    const nameOnly = parsed.tokens.slice(0, cut);
    for (const street of await streetsFor(nameOnly)) {
      if (matchStreet(street, nameOnly, []) !== null) hits.push({ street, tier: 3, approx: true });
    }
    return rank(hits);
  }

  /** Suggestions to show under the address box while someone types. */
  async function suggest(input: string, limit = 6): Promise<Suggestion[]> {
    const out: Suggestion[] = [];
    const seen = new Set<string>();
    const add = (s: Suggestion) => {
      if (seen.has(s.label) || out.length >= limit) return;
      seen.add(s.label);
      out.push(s);
    };

    const { text, postal } = extractPostal(input);
    for (const parsed of parseAddress(text)) {
      const hits = (await matchStreets(parsed)).slice(0, limit);
      const streetOnly: Suggestion[] = [];
      for (const hit of hits) {
        const base = { street: hit.street, approx: hit.approx };
        const note = communitiesNote(hit.street);
        const street: Suggestion = { ...base, label: streetLabel(hit.street), house: null, ...(note ? { note } : {}) };
        if (!parsed.number) {
          streetOnly.push(street);
          continue;
        }
        const houses = await housesOn(hit.street);
        const exact = houses.get(parsed.number);
        if (exact) {
          // A typed postal code narrows the list when a house has it; otherwise every house at the number is offered
          const fits = withPostal(exact, (h) => h, postal);
          for (const house of fits.length > 0 ? fits : exact) add({ ...base, label: house.address, house });
          continue;
        }
        // "21" while typing "217": offer the measured numbers that start that way
        const starts = Array.from(houses.keys())
          .filter((n) => n.startsWith(parsed.number!))
          .sort(compareNumbers)
          .slice(0, 4);
        for (const n of starts) for (const house of houses.get(n)!) add({ ...base, label: house.address, house });
        if (starts.length === 0) streetOnly.push(street);
      }
      streetOnly.forEach(add);
    }
    return out;
  }

  /** The answer once the homeowner commits to what they typed. */
  async function find(input: string): Promise<FindResult> {
    const { text, postal } = extractPostal(input);
    const readings = parseAddress(text).filter((p) => p.tokens.length > 0);
    if (readings.length === 0) return { status: "empty" };

    let fallback: FindResult = { status: "street_not_measured" };
    const order = ["street_not_measured", "no_number", "number_not_measured", "choose"];
    const keep = (r: FindResult) => {
      if (order.indexOf(r.status) > order.indexOf(fallback.status)) fallback = r;
    };

    for (const parsed of readings) {
      const hits = await matchStreets(parsed);
      if (hits.length === 0) continue;

      if (!parsed.number) {
        keep({ status: "no_number", street: hits[0].street });
        continue;
      }

      const number = parsed.number;
      let withHouse: { hit: StreetHit; house: House }[] = [];
      for (const hit of hits.slice(0, 12)) {
        for (const house of (await housesOn(hit.street)).get(number) ?? []) withHouse.push({ hit, house });
      }
      const option = (w: { hit: StreetHit; house: House }): Suggestion => ({ label: w.house.address, street: w.hit.street, house: w.house, approx: w.hit.approx });

      if (withHouse.length > 0) {
        // A typed postal code decides, when the data has postal codes for these houses
        if (postal && withHouse.some((w) => w.house.postal)) {
          const fits = withPostal(withHouse, (w) => w.house, postal);
          if (fits.length === 0) {
            // Say so and show what we do hold; never answer with a house at another postal code
            keep({ status: "choose", reason: "postal", postal: formatPostal(postal), options: withHouse.slice(0, 6).map(option) });
            continue;
          }
          if (fits.length === 1 && !fits[0].hit.approx) return { status: "found", house: fits[0].house };
          withHouse = fits;
        }
        const best = withHouse[0].hit.tier;
        let top = withHouse.filter((w) => w.hit.tier === best);
        const samePlaceTwice = top.length > 1 && top.every((w) => w.hit.street.key === top[0].hit.street.key);
        if (samePlaceTwice) {
          // The same address in two places: a community typed after the comma ("10 Allen Ave, Etobicoke") can settle it
          const after = parsed.tail.join("");
          const named = top.filter((w) => w.house.community && after.includes(alnum(w.house.community)));
          if (named.length === 1) top = named;
        }
        // Many towns have a Main St. Answer outright only when the typed city matches, or when no
        // city was typed and a single street in the whole survey has that name. A place we cannot
        // tie to the street (tier 2) is never answered outright: the homeowner picks, seeing the city.
        const count = (test: (tier: Tier) => boolean) => hits.filter((h) => !h.approx && test(h.tier)).length;
        const sure =
          best === 0 ||
          (best === 1 && count((tier) => tier <= 1) === 1) ||
          (best === 3 && count((tier) => tier === 3) === 1);
        if (top.length === 1 && !top[0].hit.approx && sure) return { status: "found", house: top[0].house };
        // Two places and nothing else in doubt: ask which, and list only those
        if (samePlaceTwice && top.length > 1 && !top[0].hit.approx && sure) {
          keep({ status: "choose", reason: "places", options: top.slice(0, 6).map(option) });
          continue;
        }
        keep({ status: "choose", options: withHouse.slice(0, 6).map(option) });
        continue;
      }

      // Street is measured, the number is not. Offer the closest numbers we do hold.
      const street = hits[0].street;
      if (hits[0].approx) continue;
      // "Number not measured on this street" is only true when we know which street is meant
      if (hits[0].tier === 2) continue;
      if (hits[0].tier === 1 && hits.filter((h) => !h.approx && h.tier === 1).length > 1) continue;
      const typed = parseInt(number, 10);
      const nearby = Array.from((await housesOn(street)).values())
        .flat()
        .sort((a, b) => Math.abs(parseInt(a.number, 10) - typed) - Math.abs(parseInt(b.number, 10) - typed))
        .slice(0, 6)
        .sort((a, b) => compareNumbers(a.number, b.number));
      keep({ status: "number_not_measured", street, number, nearby });
    }
    return fallback;
  }

  return { meta, suggest, find };
}

export type RoofLookup = ReturnType<typeof createRoofLookup>;

/* ── Words about the survey ────────────────────────────────────────── */

/**
 * Years of the survey flights behind the data: ["GTA2015", "York_2019"] → [2015, 2019].
 * When meta.json says how many houses use each year, years behind fewer than
 * 1 in 100 houses are left out, so a flight that touched a handful of roofs is not named.
 */
export function surveyYears(flights: string[] | undefined, housesByYear?: Record<string, number>): number[] {
  const counted = Object.entries(housesByYear ?? {}).filter(([year, n]) => /^(?:19|20)\d\d$/.test(year) && n > 0);
  if (counted.length > 0) {
    const total = counted.reduce((sum, [, n]) => sum + n, 0);
    return counted.filter(([, n]) => n >= total / 100).map(([year]) => Number(year)).sort((a, b) => a - b);
  }
  const years = new Set<number>();
  for (const flight of flights ?? []) {
    const m = flight.match(/(?:19|20)\d\d/);
    if (m) years.add(Number(m[0]));
  }
  return Array.from(years).sort((a, b) => a - b);
}

/** "from public aerial survey flights in 2015 and 2019" */
export function describeSurvey(flights: string[] | undefined, housesByYear?: Record<string, number>): string {
  const years = surveyYears(flights, housesByYear);
  if (years.length === 0) return "from public aerial survey flights";
  if (years.length === 1) return `from a public aerial survey flight in ${years[0]}`;
  return `from public aerial survey flights in ${years.slice(0, -1).join(", ")} and ${years[years.length - 1]}`;
}

/** What the newest survey means for additions built since: one honest sentence. */
export function surveyAgeNote(flights: string[] | undefined, housesByYear?: Record<string, number>): string {
  const years = surveyYears(flights, housesByYear);
  if (years.length === 0) return "Additions or changes since the survey are not included.";
  const latest = years[years.length - 1];
  if (years.length === 1 || !housesByYear) {
    return `The latest survey is from ${latest}, so additions or changes since then are not included.`;
  }
  const earlier = years.slice(0, -1);
  const earlierWords = earlier.length === 1 ? String(earlier[0]) : `${earlier.slice(0, -1).join(", ")} or ${earlier[earlier.length - 1]}`;
  return `The newest survey is from ${latest}. For some roofs an earlier one (${earlierWords}) was the clearest, so recent additions or changes may not be included.`;
}
