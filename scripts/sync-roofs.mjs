#!/usr/bin/env node
/**
 * Replace public/roofs with a roof-data export (meta.json, streets/, h/ — see the
 * job 1 data contract). Usage:  npm run roofs:sync -- /path/to/export/roofs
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
cpSync(src, dest, { recursive: true });
console.log(
  `public/roofs now holds ${meta.houses} houses on ${meta.streets} streets ` +
    `(${readdirSync(join(dest, "streets")).length} street files, ${readdirSync(join(dest, "h")).length} of ${meta.shards} shards). ` +
    `Coverage: ${meta.coverage}`
);
