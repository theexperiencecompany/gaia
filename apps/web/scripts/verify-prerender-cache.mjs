#!/usr/bin/env node
/**
 * Verify the OpenNext build output still carries usable prerenders for the
 * fully-static (`dynamicParams = false`) detail routes.
 *
 * Background: learn/compare/automate detail pages are `fallback: false`, so a
 * cold incremental cache makes the worker throw NoFallbackError and serve a
 * 404 it then caches. CI deploys never uploaded `.open-next/cache` to R2 (raw
 * `wrangler deploy` skips `populateCache`), which 404'd every detail page on
 * heygaia.io (alternative-to/for/use-cases survived — they render on demand).
 * The deploy workflow now runs `populateCache remote` before `wrangler deploy`,
 * which uploads WHATEVER is in `.open-next/cache` — including prerendered 404s
 * if build-time data loading ever breaks (a notFound() during prerender keeps
 * the build green). This script fails the build visibly before that poison can
 * ship: each spot-check path must be a complete prerender whose HTML carries
 * the entry's own metaTitle.
 *
 * Run after `opennextjs-cloudflare build`, before uploading the bundle:
 *   node scripts/verify-prerender-cache.mjs
 */
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const NEXT_DIR = join(root, ".next");
const OPEN_NEXT_CACHE_DIR = join(root, ".open-next", "cache");

// One spot-check per fallback:false route family, plus a fallback:true control.
// Markers come from the source JSON at check time — nothing hardcoded to rot.
const SPOT_CHECKS = [
  { urlPath: "en/learn/ical", dataFile: "glossary/ical.json" },
  { urlPath: "en/compare/hey-email", dataFile: "comparisons/hey-email.json" },
  { urlPath: "en/automate/slack-teams", dataFile: "combos/slack-teams.json" },
  { urlPath: "en/alternative-to/calendly", dataFile: "alternatives/calendly.json" },
];

// The signed-in app's pages hold no per-user data, so they prerender: one that turns
// dynamic (a force-dynamic, a server read of the URL) makes every click wait on the server.
const PRERENDERED_APP_PAGES = [
  "/en/c",
  "/en/dashboard",
  "/en/todos",
  "/en/integrations",
  "/en/workflows",
  "/en/briefings",
  "/en/settings/account",
];

function escapeHtml(text) {
  return text
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#x27;");
}

const failures = [];

const manifestPath = join(NEXT_DIR, "prerender-manifest.json");
if (!existsSync(manifestPath)) {
  console.error(
    `[verify-prerender-cache] prerender manifest missing: ${manifestPath} — run next build first.`,
  );
  process.exit(1);
}
const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
const routes = manifest.routes ?? {};
const notFoundRoutes = new Set(manifest.notFoundRoutes ?? []);

// The build id scopes every cache key; there must be exactly one.
let buildId = null;
try {
  buildId = readFileSync(join(NEXT_DIR, "BUILD_ID"), "utf8").trim();
} catch {
  failures.push(".next/BUILD_ID unreadable");
}
const buildCacheDir = buildId ? join(OPEN_NEXT_CACHE_DIR, buildId) : null;
if (buildCacheDir && !existsSync(buildCacheDir)) {
  failures.push(`open-next cache dir missing for build ${buildId}`);
}

// OpenNext 1.20.12 moved entries under `route-cache/APP_PAGE/<hash>/$/…`; 1.20.2
// wrote `<buildId>/<path>.cache`. Match either layout by the suffix.
function findCacheEntry(dir, urlPath, depth = 0) {
  if (!dir || depth > 6 || !existsSync(dir)) return null;
  let entries;
  try {
    entries = readdirSync(dir, { withFileTypes: true });
  } catch {
    return null;
  }
  const wanted = `${urlPath}.cache`;
  for (const entry of entries) {
    if (entry.isFile() && entry.name === wanted.slice(wanted.lastIndexOf("/") + 1)) continue;
  }
  for (const entry of entries) {
    const full = join(dir, entry.name);
    if (entry.isFile() && full.endsWith(`/${wanted}`)) return full;
    if (entry.isDirectory()) {
      const found = findCacheEntry(full, urlPath, depth + 1);
      if (found) return found;
    }
  }
  return null;
}

for (const { urlPath, dataFile } of SPOT_CHECKS) {
  const routeKey = `/${urlPath}`;
  const entry = routes[routeKey];
  if (entry?.response !== "complete") {
    failures.push(
      `${routeKey}: not a complete prerender (missing from manifest routes or response=${entry?.response})`,
    );
    continue;
  }
  if (notFoundRoutes.has(routeKey)) {
    failures.push(`${routeKey}: prerendered as not-found at build time`);
    continue;
  }
  const source = JSON.parse(
    readFileSync(join(root, "public", "data", dataFile), "utf8"),
  );
  // Hub copy carries {{CURRENT_YEAR}}; the page renders it resolved (fillCurrentYear).
  const marker = source.metaTitle?.replaceAll(
    "{{CURRENT_YEAR}}",
    String(new Date().getFullYear()),
  );
  if (!marker) {
    failures.push(`${routeKey}: source ${dataFile} has no metaTitle to check against`);
    continue;
  }
  const cacheFile = buildCacheDir
    ? findCacheEntry(buildCacheDir, urlPath)
    : null;
  if (!cacheFile) {
    failures.push(`${routeKey}: cache entry missing under ${buildCacheDir}`);
    continue;
  }
  const cached = JSON.parse(readFileSync(cacheFile, "utf8"));
  const html = cached.html ?? "";
  if (!html.includes(marker) && !html.includes(escapeHtml(marker))) {
    failures.push(
      `${routeKey}: cached HTML does not contain its metaTitle (${JSON.stringify(marker)}) — prerender likely 404'd at build time`,
    );
  }
}

for (const routeKey of PRERENDERED_APP_PAGES) {
  if (!routes[routeKey]) {
    failures.push(
      `${routeKey}: not prerendered, so opening it waits on the server (see src/app/[locale]/(main)/layout.tsx)`,
    );
  }
}

if (failures.length > 0) {
  const list = failures.map((f) => `  - ${f}`).join("\n");
  console.error(
    `[verify-prerender-cache] ${failures.length} prerender check(s) failed:\n${list}`,
  );
  process.exit(1);
}
console.log(
  `[verify-prerender-cache] ${SPOT_CHECKS.length} detail prerenders verified (complete + titled).`,
);
