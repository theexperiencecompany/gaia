#!/usr/bin/env node
/**
 * Fail the build when a page asks a visitor to download code or CSS it should not.
 *
 * Every landing page once shipped the chat send stack (dexie + the IndexedDB
 * chat store + the stream engine) through the post-OAuth toast, the PostHog SDK
 * through a static import, and the 200 KB OpenUI stylesheet through
 * globals.css. None of that shows up as a failure anywhere else: the pages
 * still render, only slower. This reads each prerendered page's own
 * <script>/<link> tags and the source maps of those chunks, so it checks
 * exactly what a visitor downloads before the page is interactive.
 *
 * Budgets and forbidden-source lists live in scripts/ci/lib/web_perf_budgets.py,
 * which scripts/ci/baselines.py (baseline-growth) ratchets so ceilings can never
 * be raised or banned modules dropped without explicit founder approval.
 *
 * Run after `next build` (needs productionBrowserSourceMaps):
 *   node scripts/verify-page-bundles.mjs
 */
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { gzipSync } from "node:zlib";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = join(root, "..", "..");
const NEXT_DIR = join(root, ".next");
const PRERENDER_DIR = join(NEXT_DIR, "server", "app");
const BUDGETS_FILE = join(repoRoot, "scripts", "ci", "lib", "web_perf_budgets.py");

const budgets = JSON.parse(execFileSync("python3", [BUDGETS_FILE], { encoding: "utf8" }));

const APP_PAGES = new Set([
  "en/c",
  "en/settings/account",
  "en/pins",
  "en/workflows",
  "en/briefings",
  "en/integrations",
  "en/todos",
  "en/dashboard",
]);

const STRICT_APP_PAGES = new Set([
  "en/c",
  "en/settings/account",
  "en/pins",
  "en/briefings",
  "en/todos",
]);

const PAGES = Object.entries(budgets.jsBudgetsKB).map(([page, maxScriptKB]) => ({
  page,
  maxScriptKB,
  maxCssKB: budgets.cssBudgetsKB[page],
  app: APP_PAGES.has(page),
  strictApp: STRICT_APP_PAGES.has(page),
}));

const compileRules = (entries) =>
  entries.map(({ label, pattern }) => ({ label, pattern: new RegExp(pattern) }));

const FORBIDDEN_SOURCES = compileRules(budgets.forbiddenLandingSources);
const APP_FORBIDDEN_SOURCES = compileRules(budgets.forbiddenAppSources);
const CHAT_FORBIDDEN_SOURCES = compileRules(budgets.forbiddenChatSources);
const FORBIDDEN_CSS = budgets.forbiddenLandingCss;

const SOURCE_MAP_URL = /\/\/# sourceMappingURL=(\S+)\s*$/;

function staticFile(href) {
  return join(NEXT_DIR, href.replace(/^\/_next\//, ""));
}

function chunkSources(chunkPath) {
  const code = readFileSync(chunkPath, "utf8");
  const mapName = code.match(SOURCE_MAP_URL)?.[1];
  if (!mapName) throw new Error(`${chunkPath} has no sourceMappingURL`);
  const map = JSON.parse(readFileSync(join(dirname(chunkPath), mapName), "utf8"));
  const sections = map.sections ? map.sections.map((section) => section.map) : [map];
  return sections.flatMap((section) => section.sources ?? []);
}

/** One line per page and offender, naming the first chunk that carries it. */
const failures = new Map();
function fail(page, label, detail) {
  const key = `/${page}: ${label}`;
  if (!failures.has(key)) failures.set(key, `${key} (${detail})`);
}

for (const { page, maxScriptKB, maxCssKB, app, strictApp } of PAGES) {
  const htmlPath = join(PRERENDER_DIR, `${page}.html`);
  if (!existsSync(htmlPath)) {
    fail(page, "no prerendered HTML", htmlPath);
    continue;
  }
  const html = readFileSync(htmlPath, "utf8");
  // noModule scripts are Next's legacy-browser polyfills, which ship without a map.
  const scripts = new Set(
    [...html.matchAll(/<script[^>]+src="(\/_next\/static\/[^"]+\.js)"[^>]*>/g)]
      .filter((m) => !/noModule/i.test(m[0]))
      .map((m) => m[1]),
  );
  const styles = new Set(
    [...html.matchAll(/<link[^>]+href="(\/_next\/static\/[^"]+\.css)"/g)].map((m) => m[1]),
  );
  if (scripts.size === 0) fail(page, "no eager scripts found", htmlPath);

  const scriptKB = Math.round(
    [...scripts].reduce((sum, script) => sum + gzipSync(readFileSync(staticFile(script))).length, 0) / 1024,
  );
  const cssKB = Math.round(
    [...styles].reduce((sum, style) => sum + gzipSync(readFileSync(staticFile(style))).length, 0) / 1024,
  );
  console.log(
    `[verify-page-bundles] /${page}: ${scriptKB} KB JS (limit ${maxScriptKB}), ${cssKB} KB CSS (limit ${maxCssKB})`,
  );
  if (scriptKB > maxScriptKB) fail(page, "too much JavaScript", `${scriptKB} KB, limit ${maxScriptKB} KB`);
  if (typeof maxCssKB === "number" && cssKB > maxCssKB) {
    fail(page, "too much CSS", `${cssKB} KB, limit ${maxCssKB} KB`);
  }

  const forbidden = app
    ? strictApp
      ? [...APP_FORBIDDEN_SOURCES, ...CHAT_FORBIDDEN_SOURCES]
      : APP_FORBIDDEN_SOURCES
    : FORBIDDEN_SOURCES;
  for (const script of scripts) {
    for (const source of chunkSources(staticFile(script))) {
      for (const { label, pattern } of forbidden) {
        if (pattern.test(source)) fail(page, label, `${script}: ${source}`);
      }
    }
  }
  if (app) continue;
  for (const style of styles) {
    const css = readFileSync(staticFile(style), "utf8");
    for (const { label, needle } of FORBIDDEN_CSS) {
      if (css.includes(needle)) fail(page, label, style);
    }
  }
}

if (failures.size > 0) {
  const list = [...failures.values()].map((f) => `  - ${f}`).join("\n");
  console.error(
    `[verify-page-bundles] ${failures.size} page bundle check(s) failed:\n${list}`,
  );
  process.exit(1);
}
console.log(
  `[verify-page-bundles] ${PAGES.length} pages are within their JS and CSS limits, and no landing or app route eagerly loads forbidden heavy/dev modules.`,
);
