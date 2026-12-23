#!/usr/bin/env node
/**
 * Put worker/ in front of the built OpenNext worker: its entry becomes worker.base.js, and worker/edge-worker.mjs takes its place.
 * Also writes edge-routes.mjs: the build's id, and its list of which routes are prerendered, translated or part of the signed-in app.
 * Run after `opennextjs-cloudflare build`, from apps/web.
 */
import { copyFileSync, existsSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { locales } from "../src/i18n/config.ts";
import { isTranslatedPath } from "../src/i18n/translatedRoutes.ts";
import { edgeRoutes } from "../worker/route-table.mjs";

const WORKER_SOURCES = path.join(import.meta.dirname, "../worker");
const NEXT = path.join(process.cwd(), ".next");
const OUT = path.join(process.cwd(), ".open-next");
const ENTRY = "edge-worker.mjs";
const BUILD_ONLY = new Set([ENTRY, "route-table.mjs"]);

const worker = path.join(OUT, "worker.js");
const base = path.join(OUT, "worker.base.js");
if (!existsSync(worker)) {
  console.error("wrap-edge-worker: .open-next/worker.js missing; run opennextjs-cloudflare build first");
  process.exit(1);
}
// A rerun finds the worker already wrapped; wrapping the wrapper would make it import itself.
if (!existsSync(base)) copyFileSync(worker, base);

const readManifest = (file) => JSON.parse(readFileSync(path.join(NEXT, file), "utf8"));
const routes = edgeRoutes({
  appPathRoutes: readManifest("app-path-routes-manifest.json"),
  prerenderManifest: readManifest("prerender-manifest.json"),
  locales,
  isTranslatedPath,
});

writeFileSync(
  path.join(OUT, "edge-routes.mjs"),
  `export const BUILD_ID = ${JSON.stringify(readFileSync(path.join(NEXT, "BUILD_ID"), "utf8").trim())};
const ROUTES = ${JSON.stringify(routes)}.map((route) => ({ ...route, pattern: new RegExp(route.source) }));
export const edgeRoute = (pathname) => ROUTES.find(({ pattern }) => pattern.test(pathname));
`,
);
for (const file of readdirSync(WORKER_SOURCES))
  if (!BUILD_ONLY.has(file)) copyFileSync(path.join(WORKER_SOURCES, file), path.join(OUT, file));
copyFileSync(path.join(WORKER_SOURCES, ENTRY), worker);
console.log(`wrap-edge-worker: ${routes.length} routes, ${routes.filter((route) => route.prerendered).length} prerendered`);
