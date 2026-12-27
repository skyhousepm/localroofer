import { readFileSync, readdirSync } from "fs";
import path from "path";
import type { RoofMeta } from "./roofLookup";

/**
 * Server-side facts about the roof data in public/roofs, read once when pages
 * are built, so pages can say where roofs have been measured without the
 * browser fetching anything first. Missing or broken data means "no coverage",
 * never a failed build.
 */
const ROOFS_DIR = path.join(process.cwd(), "public", "roofs");

let meta: RoofMeta | null | undefined;
let cities: Set<string> | undefined;

const alnum = (text: string) => text.toLowerCase().replace(/[^a-z0-9]/g, "");

export function getRoofMeta(): RoofMeta | null {
  if (meta === undefined) {
    try {
      const parsed = JSON.parse(readFileSync(path.join(ROOFS_DIR, "meta.json"), "utf8")) as RoofMeta;
      meta = Number.isInteger(parsed.shards) && parsed.shards > 0 ? parsed : null;
    } catch {
      meta = null;
    }
  }
  return meta;
}

/** True when at least one measured street is in this city ("Richmond Hill"). */
export function isCityMeasured(cityName: string): boolean {
  if (!cities) {
    cities = new Set();
    try {
      const dir = path.join(ROOFS_DIR, "streets");
      for (const file of readdirSync(dir)) {
        if (!file.endsWith(".json")) continue;
        const rows = JSON.parse(readFileSync(path.join(dir, file), "utf8")) as unknown[];
        for (const row of rows) {
          if (Array.isArray(row) && typeof row[1] === "string" && row[1]) cities.add(alnum(row[1]));
        }
      }
    } catch {
      /* no data yet */
    }
  }
  return cities.has(alnum(cityName));
}
