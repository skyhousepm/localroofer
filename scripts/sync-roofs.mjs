#!/usr/bin/env node
/**
 * Replace public/roofs with a roof-data export (meta.json, streets/, h/ — see the
 * job 1 data contract). Usage:  npm run roofs:sync -- /path/to/export
 * The site reads streets/{p}.json files, so give it the pipeline's export
 * folder, not the try-it page's roofs folder (that one packs them into one file).
 */
import { cpSync, existsSync, readFileSync, readdirSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const src = process.argv[2] && resolve(process.argv[2]);
const dest = join(dirname(fileURLToPath(import.meta.url)), "..", "public", "roofs");

if (!src || !existsSync(join(src, "meta.json")) || !existsSync(join(src, "streets")) || !existsSync(join(src, "h"))) {
  console.error("Usage: npm run roofs:sync -- <export dir holding meta.json, streets/ and h/>");
  process.exit(1);
}

const meta = JSON.parse(readFileSync(join(src, "meta.json"), "utf8"));
if (!Number.isInteger(meta.shards) || meta.shards < 1) {
  console.error("meta.json has no valid \"shards\" count — not copying.");
  process.exit(1);
}

rmSync(dest, { recursive: true, force: true });
// Only what the site reads: meta.json, streets/ and h/. The export's stats.json (pipeline
// statistics) and the try-it page's packed streets.json stay out of the public folder.
const skip = new Set([join(src, "stats.json"), join(src, "streets.json")]);
cpSync(src, dest, { recursive: true, filter: (from) => !skip.has(from) });
console.log(
  `public/roofs now holds ${meta.houses} houses on ${meta.streets} streets ` +
    `(${readdirSync(join(dest, "streets")).length} street files, ${readdirSync(join(dest, "h")).length} of ${meta.shards} shards). ` +
    `Coverage: ${meta.coverage}`
);
