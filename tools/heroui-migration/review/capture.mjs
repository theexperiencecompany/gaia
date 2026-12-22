#!/usr/bin/env node
/**
 * Captures one build: every inventory target at both viewports, the full page
 * plus every state in review/states.json.
 *
 *   node review/capture.mjs --label before --run 1 [--base URL] [--out DIR] [--only keys] [--workers 4]
 *
 * Output: <out>/shots/<label>/run<N>/<viewport>/<file>.png and
 *         <out>/shots/<label>/run<N>/manifest.json
 * --measure also writes <file>.json beside each shot: the contrast of its text and pictures
 * (theme.mjs), which theme-report.mjs compares between "after" and "light".
 * Run it twice per build: compare.mjs treats pixels that differ between two runs
 * of the same build as noise and masks them before diffing the builds.
 */
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium, closeContext, within, finishAnimations, load, networkQuiet, newContext, resolveStep, shootFullPage } from "./browser.mjs";
import { measureWindow } from "./theme.mjs";
import { DEFAULT_OUT, fileOf, MAX_PAGE_HEIGHT, stateId, VIEWPORTS, WEB_BASE } from "./config.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const argv = process.argv.slice(2);
const arg = (n, d) => {
  const i = argv.indexOf(`--${n}`);
  return i === -1 ? d : argv[i + 1];
};
const LABEL = arg("label");
if (!(LABEL in WEB_BASE)) throw new Error("--label before|after|light is required");
const THEME = LABEL === "light" ? "light" : "dark";
const MEASURE = argv.includes("--measure");
const RUN = Number(arg("run", 1));
const BASE = arg("base", WEB_BASE[LABEL]);
const OUT = resolve(arg("out", DEFAULT_OUT));
const ONLY = arg("only")?.split(",");
const AREAS = arg("areas")?.split(",");
const WORKERS = Number(arg("workers", 4));
const DIR = join(OUT, "shots", LABEL, `run${RUN}`);

const inventory = JSON.parse(readFileSync(join(OUT, "inventory.json"), "utf8"));
const seed = JSON.parse(readFileSync(join(OUT, "seed-state.json"), "utf8"));
const states = JSON.parse(readFileSync(join(HERE, "states.json"), "utf8"));

const jobs = [];
for (const target of inventory.targets.filter((t) => (!ONLY || ONLY.includes(t.key)) && (!AREAS || AREAS.includes(t.area)))) {
  const list = states[target.key];
  // A route added since discover.mjs last ran still gets its page shot.
  if (!Array.isArray(list)) console.log(`  ${target.key}: page only, no states recorded (discover.mjs --only ${target.key})`);
  for (const vp of VIEWPORTS) jobs.push({ target, vp, steps: list ?? [] });
}

/** A light capture that silently rendered dark would pass every check. A page outside the app layout (404) has no theme. */
async function assertTheme(page) {
  const shown = await page.evaluate(() => document.documentElement.className.match(/\b(dark|light)\b/)?.[1] ?? null);
  if (shown && shown !== THEME) throw new Error(`rendered in ${shown}, not ${THEME}`);
}

async function shootBase(page, job, entry) {
  const facts = await load(page, BASE, job.target);
  Object.assign(entry, facts);
  const file = join(DIR, job.vp.name, fileOf(job.target.key, "base"));
  await assertTheme(page);
  const { truncated, measured } = await shootFullPage(page, job.vp, file, MAX_PAGE_HEIGHT, { measure: MEASURE });
  if (measured) writeFileSync(`${file}.json`, JSON.stringify(measured));
  entry.file = `${job.vp.name}/${fileOf(job.target.key, "base")}`;
  entry.truncated = truncated;
}

async function shootState(page, job, step, entry) {
  await load(page, BASE, job.target, { wholePage: false });
  const loc = await resolveStep(page, step);
  if ((await loc.count()) === 0) {
    entry.missing = true;
    return;
  }
  if (!(await loc.isVisible())) {
    entry.hidden = true;
    return;
  }
  await loc.scrollIntoViewIfNeeded();
  await networkQuiet(page, 400, 6000);
  if (step.action === "hover") await loc.hover({ timeout: 8000 });
  else await loc.click({ timeout: 8000 });
  await page.waitForTimeout(step.action === "hover" ? 900 : 600);
  await finishAnimations(page);
  const file = join(DIR, job.vp.name, fileOf(job.target.key, stateId(step)));
  await page.screenshot({ path: file, animations: "disabled", caret: "hide" });
  if (MEASURE) writeFileSync(`${file}.json`, JSON.stringify(await measureWindow(page)));
  entry.file = `${job.vp.name}/${fileOf(job.target.key, stateId(step))}`;
}

for (const vp of VIEWPORTS) mkdirSync(join(DIR, vp.name), { recursive: true });
const browser = await chromium.launch();
const log = { blocked: new Set(), fetched: new Set() };
const results = [];
let done = 0;
const total = jobs.reduce((n, j) => n + 1 + j.steps.length, 0);

async function worker() {
  const contexts = {};
  while (jobs.length) {
    const job = jobs.shift();
    const ctxKey = `${job.vp.name}|${job.target.user}`;
    contexts[ctxKey] ??= await newContext(browser, { vp: job.vp, user: job.target.user, seed, cacheDir: join(OUT, "netcache"), log, theme: THEME });
    const page = await contexts[ctxKey].newPage();
    for (const step of [null, ...job.steps]) {
      const entry = { key: job.target.key, vp: job.vp.name, state: stateId(step), kind: step?.kind ?? "page", stateLabel: step ? `${step.action} ${step.role} "${step.name}"${step.nth ? ` #${step.nth + 1}` : ""}` : "full page" };
      try {
        if (step) await shootState(page, job, step, entry);
        else await shootBase(page, job, entry);
      } catch (e) {
        entry.error = String(e.message).split("\n")[0];
      }
      results.push(entry);
      done++;
      if (done % 25 === 0 || done === total) process.stdout.write(`\r  ${LABEL} run${RUN}: ${done}/${total}`);
    }
    await page.close();
  }
  for (const c of Object.values(contexts)) await closeContext(c);
}

try {
  await Promise.all(Array.from({ length: WORKERS }, worker));
} finally {
  await within(10_000, browser.close());
}
// A partial capture (--only / --areas) replaces its own targets' entries in the run's manifest.
const manifestPath = join(DIR, "manifest.json");
const previous = existsSync(manifestPath) && (ONLY || AREAS) ? JSON.parse(readFileSync(manifestPath, "utf8")) : null;
const captured = new Set(results.map((r) => r.key));
const shots = [...(previous?.shots ?? []).filter((s) => !captured.has(s.key)), ...results];
shots.sort((a, b) => `${a.key}|${a.vp}|${a.state}`.localeCompare(`${b.key}|${b.vp}|${b.state}`));
const manifest = {
  label: LABEL,
  run: RUN,
  base: BASE,
  capturedAt: new Date().toISOString(),
  seededAt: seed.seededAt,
  blockedMutations: [...new Set([...(previous?.blockedMutations ?? []), ...log.blocked])].sort(),
  thirdPartyFetched: [...new Set([...(previous?.thirdPartyFetched ?? []), ...log.fetched])].sort(),
  shots,
};
writeFileSync(manifestPath, JSON.stringify(manifest, null, 1));
const errors = results.filter((r) => r.error);
console.log(`\n  ${results.filter((r) => r.file).length} shots, ${errors.length} errors, ${results.filter((r) => r.missing).length} missing triggers -> ${DIR}`);
for (const e of errors.slice(0, 15)) console.log(`    ${e.key} [${e.vp}] ${e.state}: ${e.error}`);
// A browser that hung on close still holds the process open.
process.exit(0);
