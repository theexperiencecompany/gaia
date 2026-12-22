#!/usr/bin/env node
/** Write the generated palette sheets from palette.mjs; `--check` fails when a committed file is stale. */
import fs from "node:fs";
import path from "node:path";
import { renderScopes, renderTheme } from "./palette.mjs";

const OUT = path.resolve(import.meta.dirname, "../src/app/styles/generated");
const SHEETS = { "palette-theme.css": renderTheme(), "palette-scopes.css": renderScopes() };

const stale = Object.entries(SHEETS).filter(([name, css]) => {
  const file = path.join(OUT, name);
  return !fs.existsSync(file) || fs.readFileSync(file, "utf8") !== css;
});

if (process.argv.includes("--check") && stale.length) {
  console.error(`generate-palette: stale ${stale.map(([name]) => name).join(", ")}; run \`pnpm palette\` and commit the result`);
  process.exit(1);
}
for (const [name, css] of stale) fs.writeFileSync(path.join(OUT, name), css);
