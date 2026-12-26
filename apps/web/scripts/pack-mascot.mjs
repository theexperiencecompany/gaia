#!/usr/bin/env node
/**
 * Write the tightly packed copies of GAIA's player and animation that worker/static-files.mjs serves.
 * Run after `opennextjs-cloudflare build`, before `wrangler deploy`.
 */
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { brotliCompressSync, constants, gunzipSync } from "node:zlib";
import { PACKED_SUFFIX, TIGHTLY_PACKED } from "../worker/static-files.mjs";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const MEDIA_DIR = join(root, ".open-next/assets/_next/static/media");
const params = {
  [constants.BROTLI_PARAM_QUALITY]: constants.BROTLI_MAX_QUALITY,
  [constants.BROTLI_PARAM_LGWIN]: constants.BROTLI_MAX_WINDOW_BITS,
};

const names = readdirSync(MEDIA_DIR);
for (const { file } of TIGHTLY_PACKED) {
  const name = names.find((candidate) => file.test(`/${candidate}`));
  if (!name) {
    console.error(`[pack-mascot] no file in ${MEDIA_DIR} matches ${file}`);
    process.exit(1);
  }
  const sent = readFileSync(join(MEDIA_DIR, name));
  const packed = brotliCompressSync(name.endsWith(".gz") ? gunzipSync(sent) : sent, { params });
  writeFileSync(join(MEDIA_DIR, name + PACKED_SUFFIX), packed);
  console.log(`[pack-mascot] ${name}: ${Math.round(packed.length / 1024)} KB packed`);
}
