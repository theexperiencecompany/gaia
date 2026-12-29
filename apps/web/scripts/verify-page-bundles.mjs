#!/usr/bin/env node
/**
 * Fail the build when a page asks a visitor to download code it should not.
 *
 * Every landing page once shipped the chat send stack (dexie + the IndexedDB
 * chat store + the stream engine) through the post-OAuth toast, the PostHog SDK
 * through a static import, and the 200 KB OpenUI stylesheet through
 * globals.css. None of that shows up as a failure anywhere else: the pages
 * still render, only slower. This reads each prerendered page's own
 * <script>/<link> tags and the source maps of those chunks, so it checks
 * exactly what a visitor downloads before the page is interactive.
 *
 * The chat page once grew to 1.4 MB of JavaScript the same silent way, so every
 * page here also has a limit on its total, gzipped.
 *
 * Run after `next build` (needs productionBrowserSourceMaps):
 *   node scripts/verify-page-bundles.mjs
 */
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { gzipSync } from "node:zlib";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const NEXT_DIR = join(root, ".next");
const PRERENDER_DIR = join(NEXT_DIR, "server", "app");

/**
 * maxScriptKB is what the page weighed plus ~6-8% headroom. Over it, load the
 * new code when it is needed (`clientLazy`, `import()`); raise the limit only
 * for code the first view genuinely needs.
 */
const PAGES = [
  { page: "en", maxScriptKB: 330 },
  { page: "en/pricing", maxScriptKB: 385 },
  { page: "en/compare/motion", maxScriptKB: 345 },
  { page: "en/for/consultants", maxScriptKB: 365 },
  { page: "en/blog/why-open-source", maxScriptKB: 565 },
  // The sign-in card needs React, the router and GAIA's player, and nothing of the site's.
  { page: "en/login", maxScriptKB: 300 },
  { page: "en/signup", maxScriptKB: 300 },
  // Authenticated app routes: keep settings panels lazy, card-kit heavy
  // renderers split, and heavy page deps off initial scripts.
  { page: "en/c", maxScriptKB: 760, app: true, strictApp: true },
  { page: "en/settings/account", maxScriptKB: 615, app: true, strictApp: true },
  { page: "en/pins", maxScriptKB: 620, app: true, strictApp: true },
  { page: "en/workflows", maxScriptKB: 675, app: true },
  { page: "en/briefings", maxScriptKB: 650, app: true, strictApp: true },
  { page: "en/integrations", maxScriptKB: 780, app: true },
  { page: "en/todos", maxScriptKB: 820, app: true, strictApp: true },
  { page: "en/dashboard", maxScriptKB: 885, app: true },
];

/** Source-map paths that must never be in a landing page's eager scripts. */
const FORBIDDEN_SOURCES = [
  { label: "dexie", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?dexie\// },
  { label: "posthog-js", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?posthog-js\// },
  { label: "chat IndexedDB store", pattern: /apps\/web\/src\/lib\/db\// },
  { label: "chat stream engine", pattern: /apps\/web\/src\/features\/chat\/stream\// },
];

/**
 * Heavy or dev-only modules that must never be eagerly bundled into any
 * authenticated app route's initial scripts (must stay lazy behind `clientLazy`
 * / `import()` or tree-shaken out of production).
 */
const APP_FORBIDDEN_SOURCES = [
  { label: "highlight.js", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?highlight\.js\// },
  { label: "refractor", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?refractor\// },
  { label: "mermaid", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?mermaid\// },
  { label: "livekit-client", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?livekit-client\// },
  { label: "onnxruntime-web", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?onnxruntime-web\// },
  { label: "maplibre-gl", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?maplibre-gl\// },
  { label: "recharts", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?recharts\// },
  { label: "@tiptap", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?@tiptap\// },
  { label: "@supermemory/memory-graph", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?@supermemory\/memory-graph\// },
  { label: "streamdown", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?streamdown\// },
  { label: "katex", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?katex\// },
  { label: "ModelSelectorDevControls", pattern: /ModelSelectorDevControls/ },
  { label: "agentation", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?agentation\// },
  { label: "@radix-ui/react-accordion", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?@radix-ui\/react-accordion\// },
  { label: "@radix-ui/react-tooltip", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?@radix-ui\/react-tooltip\// },
  { label: "@radix-ui/react-context-menu", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?@radix-ui\/react-context-menu\// },
];

/**
 * Heavy page-specific packages that must stay off `/en/c` and `/en/settings/account`
 * (still legitimately used by `/en/workflows` or `/en/integrations`).
 */
const CHAT_FORBIDDEN_SOURCES = [
  { label: "cronstrue", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?cronstrue\// },
  { label: "fuse.js", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?fuse\.js\// },
  { label: "@radix-ui/react-dropdown-menu", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?@radix-ui\/react-dropdown-menu\// },
  { label: "@radix-ui/react-avatar", pattern: /node_modules\/(?:\.pnpm\/[^/]+\/node_modules\/)?@radix-ui\/react-avatar\// },
];

/** Selectors that must never be in a landing page's render-blocking CSS. */
// .openui-card is react-ui's own Card; GAIA's .openui-document rules for its editor are global on purpose.
const FORBIDDEN_CSS = [{ label: "OpenUI component styles", needle: ".openui-card" }];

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

for (const { page, maxScriptKB, app, strictApp } of PAGES) {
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
  console.log(`[verify-page-bundles] /${page}: ${scriptKB} KB of JavaScript (limit ${maxScriptKB})`);
  if (scriptKB > maxScriptKB) fail(page, "too much JavaScript", `${scriptKB} KB, limit ${maxScriptKB} KB`);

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
  `[verify-page-bundles] ${PAGES.length} pages are within their JavaScript limit, and no landing or app route eagerly loads forbidden heavy/dev modules.`,
);
