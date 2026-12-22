#!/usr/bin/env node
/**
 * What a reader loses by switching to light, on every page and opened state.
 *
 *   node review/theme-report.mjs [--out DIR]
 *
 * Compares the measurements capture.mjs --measure wrote for "after" (dark) and "light".
 * Writes <out>/report/theme.json, prints one line per finding, and exits 1 when there is one
 * or when a page could not be compared, so a screen that failed to render never reads as fine.
 */
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { DEFAULT_OUT } from "./config.mjs";
import { idOf, lostInLight } from "./theme.mjs";

const at = process.argv.indexOf("--out");
const OUT = resolve(at === -1 ? DEFAULT_OUT : process.argv[at + 1]);
const dir = (label) => join(OUT, "shots", label, "run1");
const readJson = (file) => JSON.parse(readFileSync(file, "utf8"));
const manifest = (label) => readJson(join(dir(label), "manifest.json")).shots;

const darkShots = new Map(manifest("after").map((s) => [`${s.key}|${s.vp}|${s.state}`, s]));
/** What reads on the plain light page: under an opened menu's dimming it is out of focus, not broken. */
const readsOnPage = new Map();
const report = [];
for (const light of manifest("light").sort((a, b) => Number(b.state === "base") - Number(a.state === "base"))) {
  const dark = darkShots.get(`${light.key}|${light.vp}|${light.state}`);
  const shot = { key: light.key, vp: light.vp, state: light.stateLabel, file: light.file ?? null };
  const measures = [join(dir("after"), `${dark?.file}.json`), join(dir("light"), `${light.file}.json`)];
  if (dark?.file && light.file && measures.every(existsSync)) {
    const findings = lostInLight(...measures.map(readJson));
    const page = `${light.key}|${light.vp}`;
    if (light.state === "base") {
      const lost = new Set(findings.map(idOf));
      const shown = readJson(measures[1]);
      readsOnPage.set(page, new Set([...shown.texts, ...shown.icons].map(idOf).filter((id) => !lost.has(id))));
    }
    const behind = light.state === "base" ? null : readsOnPage.get(page);
    report.push({ ...shot, findings: findings.filter((f) => !behind?.has(idOf(f))) });
  } else if (dark?.file || light.error) {
    report.push({ ...shot, failed: light.error ?? "shown in dark, missing in light", findings: [] });
  }
}

mkdirSync(join(OUT, "report"), { recursive: true });
writeFileSync(join(OUT, "report", "theme.json"), JSON.stringify(report, null, 1));

const bad = report.filter((r) => r.failed || r.findings.length);
for (const r of bad) {
  console.log(`${r.key} [${r.vp}] ${r.state}${r.failed ? `: ${r.failed}` : ""}`);
  for (const f of r.findings) console.log(`    ${f.kind} ${f.light}${f.dark === null ? "" : ` (dark ${f.dark})`} "${f.text}" ${f.cls}`);
}
console.log(`\n${report.length} screens compared, ${bad.length} lose something in light`);
process.exit(bad.length ? 1 : 0);
