import bundleAnalyzer from "@next/bundle-analyzer";
import createMDX from "@next/mdx";
import { withSentryConfig } from "@sentry/nextjs/config";
import fs from "node:fs";
import os from "node:os";
import createNextIntlPlugin from "next-intl/plugin";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  expandCanonicalRedirects,
  RETIRED_PAGE_PAIRS,
} from "./canonical-redirects.mjs";
import { STATIC_PAGE_GENERATION_TIMEOUT_SECONDS } from "./build-rate-limit.mjs";
import { IMAGE_QUALITIES } from "./image-qualities.mjs";
import { NEXT_SECURITY_HEADER_RULES } from "./security-headers.mjs";
import { settingsRedirects } from "./settings-redirects.mjs";
import { POSTHOG_HOST } from "./third-party-origins.mjs";
import { vanityRedirects } from "./vanity-redirects.mjs";

const withNextIntl = createNextIntlPlugin("./src/i18n/request.ts");

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

// In a worktrunk worktree, apps/web/node_modules symlinks to the primary
// worktree's dir, which the default Turbopack root (../..) treats as an
// out-of-root symlink and refuses; bump root up one level so it stays inside (non-worktree checkouts have a real node_modules and are unaffected).
const webNodeModules = path.join(__dirname, "node_modules");
const isWorktreeWithSharedDeps =
  fs.existsSync(webNodeModules) &&
  fs.lstatSync(webNodeModules).isSymbolicLink();
const turbopackRoot = isWorktreeWithSharedDeps
  ? path.join(__dirname, "../../..")
  : path.join(__dirname, "../..");

/** A public page that lives with the sign-in pages, whose layout it shares. */
const SIGNUP_SECTION = "signup";

/** The first path segment of every public route: each static (landing) directory that holds one, the guides the [guide] route serves, and sign-up. */
function publicSections() {
  const landingDir = path.join(__dirname, "src/app/[locale]/(landing)");
  const staticSections = fs
    .readdirSync(landingDir, { withFileTypes: true })
    .filter(
      (entry) =>
        entry.isDirectory() &&
        !entry.name.startsWith("[") &&
        fs.readdirSync(path.join(landingDir, entry.name), { recursive: true })
          .some((file) => /(^|\/)page\.(tsx|mdx)$/.test(String(file))),
    )
    .map((entry) => entry.name);
  const guides = JSON.parse(
    fs.readFileSync(path.join(__dirname, "public/data/guides/_slugs.json"), "utf8"),
  );
  return [...staticSections, ...guides, SIGNUP_SECTION];
}

const withBundleAnalyzer = bundleAnalyzer({
  enabled: process.env.ANALYZE === "true",
});

// The Cloudflare Image Resizing loader (/cdn-cgi/image/) is only valid served
// through the Cloudflare edge (see cf:build/deploy/preview in package.json);
// every other build (Docker) leaves it unset and falls back to Next's built-in optimizer, else images 404 off-edge.
const useCloudflareImageLoader = process.env.IMAGE_LOADER === "cloudflare";

// PostHog proxies through /ingest to stay first-party and survive ad blockers,
// following NEXT_PUBLIC_POSTHOG_HOST for region-correct ingestion. PostHog Cloud
// serves SDK bundles from a sibling <region>-assets host; self-hosted uses the same origin (the unmatched fallback).
const posthogAssetsHost = POSTHOG_HOST.replace(
  /^(https?:\/\/)(us|eu)\.i\.posthog\.com$/,
  "$1$2-assets.i.posthog.com",
);

const nextConfig = {
  // Dev only (ignored in prod): Next 15+ refuses to serve /_next/* to any origin
  // but localhost, so opening the dev server from a phone on LAN/Tailscale got
  // 403 scripts and never hydrated. These are the private ranges devices sit on.
  allowedDevOrigins: [
    "192.168.*.*",
    "10.*.*.*",
    "172.*.*.*",
    "100.*.*.*",
    "*.local",
    "*.ts.net",
    "*.*.ts.net",
  ],
  // Next's dev-server dedup locks on distDir, refusing a second `next dev` for
  // the same directory. A dedicated dist dir (agents driving the app while a
  // human dev server runs) lifts that without touching the default build.
  ...(process.env.NEXT_DIST_DIR ? { distDir: process.env.NEXT_DIST_DIR } : {}),
  // Browser source maps are uploaded to Sentry and checked by verify-page-bundles
  // in Cloudflare production builds; sampled web-screens and self-host images do not use them.
  productionBrowserSourceMaps:
    process.env.FORCE_SOURCE_MAPS === "true" ||
    (process.env.PRERENDER_SAMPLE !== "true" &&
      process.env.NEXT_PUBLIC_GAIA_SELFHOST !== "true"),
  staticPageGenerationTimeout: STATIC_PAGE_GENERATION_TIMEOUT_SECONDS,
  // OpenNext file-traces every public/*.wasm into the Worker (even in unrelated
  // routes' .nft.json), collecting the desktop-only ~12MiB wake-word WASM past
  // Cloudflare's 10MiB limit. Exclude it from the Worker; it is still served as a static asset.
  ...(useCloudflareImageLoader
    ? { outputFileTracingExcludes: { "*": ["**/public/wake-word/**"] } }
    : {}),
  compiler: {
    removeConsole:
      process.env.NODE_ENV === "production"
        ? {
            exclude: ["error"],
          }
        : false,
  },
  // next dev otherwise rewrites the tracked CLAUDE.md (AGENTS.md symlink) whenever its
  // managed block's text differs; the docs pointer lives there as plain text instead.
  agentRules: false,
  reactStrictMode: true,
  // Auto-memoize React components, callbacks, and JSX in production builds via
  // Turbopack's native Rust React Compiler (kept off in `next dev` where it adds
  // ~1.7 GB of retained dev-server RAM with no HMR benefit).
  ...(process.env.NODE_ENV === "production" ? { reactCompiler: true } : {}),
  // Enable standalone output for Electron desktop app bundling
  // This creates a minimal production server with all dependencies
  output: "standalone",
  // Explicitly set turbopack workspace root to silence inference warning.
  // Resolved above as `turbopackRoot` to handle worktrunk worktrees correctly.
  turbopack: {
    root: turbopackRoot,
    // GAIA's art (features/mascot/config/art.ts) is 350 pictures looked up by path: only
    // their addresses are wanted, not next/image's size and blur for each.
    rules: { "*.webp": { condition: { query: "?url" }, type: "asset" } },
    // node:* aliases rewrite Node built-in specifiers to bare form so Turbopack
    // doesn't emit chunks named [externals]_node:foo_*.js — the colon is illegal
    // on NTFS and breaks `next build` on Windows during standalone tracing (breaks the Electron Windows installer). See vercel/next.js#86194.
    resolveAlias: {
      "@card-kit": "./src/components/card-kit/index.tsx",
      "@card-kit/*": "./src/components/card-kit/*",
      "@icons": "@theexperiencecompany/gaia-icons/solid-rounded",
      // Wake-word ORT stays out of the Worker's server chunk (10MiB limit); the browser keeps it.
      ...(useCloudflareImageLoader
        ? {
            "onnxruntime-web": "./scripts/empty-module.mjs",
            "onnxruntime-web/wasm": {
              browser:
                "./node_modules/onnxruntime-web/dist/ort.wasm.bundle.min.mjs",
              default: "./scripts/empty-module.mjs",
            },
          }
        : {}),
      // Stub out unused heavy deps: Turbopack has no `alias: false`, so they
      // point to a tiny empty module that exports a no-op proxy.
      cytoscape: "./scripts/empty-module.mjs",
      "cytoscape-cose-bilkent": "./scripts/empty-module.mjs",
      "cytoscape-fcose": "./scripts/empty-module.mjs",
      "node:inspector": "inspector",
      "node:fs": "fs",
      "node:fs/promises": "fs/promises",
      "node:path": "path",
      "node:stream": "stream",
      "node:stream/web": "stream/web",
      "node:url": "url",
      "node:util": "util",
      "node:crypto": "crypto",
      "node:buffer": "buffer",
      "node:os": "os",
      "node:child_process": "child_process",
      "node:http": "http",
      "node:https": "https",
      "node:net": "net",
      "node:tls": "tls",
      "node:zlib": "zlib",
      "node:events": "events",
      "node:async_hooks": "async_hooks",
      "node:assert": "assert",
      "node:querystring": "querystring",
      "node:worker_threads": "worker_threads",
      "node:process": "process",
      "node:perf_hooks": "perf_hooks",
      "node:diagnostics_channel": "diagnostics_channel",
    },
  },
  typescript: {
    // Next's own check spawns the tsc inside the typescript package, which is
    // not the compiler this repo uses. The build script runs tsrs first.
    ignoreBuildErrors: true,
  },
  experimental: {
    // Under an agent, next dev otherwise exits on its first start to show an upgrade
    // nudge, which half-boots a stack whose API keeps serving.
    agentUpgrade: false,
    // prefetchInlining stays OFF until OpenNext serves Next's segment-prefetch
    // protocol (as of @opennextjs/cloudflare 1.20.2 it doesn't — /_tree gets the
    // full build-time RSC payload, no x-nextjs-postponed header). With inlining on, the client marks the route cache stale and refetches at ~5 req/s per visible <Link> (observed heygaia.io /signup, 2026-08-18).
    prefetchInlining: false,
    // Use Next 16's native Rust React Compiler inside Turbopack in production builds.
    ...(process.env.NODE_ENV === "production"
      ? { turbopackRustReactCompiler: true }
      : {}),
    // Reclaim Turbopack's in-memory cache aggressively once persisted to disk,
    // keeping long-running `next dev` sessions from holding 2-3 GB of RAM.
    turbopackGc: true,
    turbopackMemoryEviction: "full",
    // Warm-start new git/Conductor worktrees from the main checkout's Turbopack
    // dev cache instead of cold-compiling from scratch.
    turbopackSeedCacheFromWorktree: true,
    // Skip extracting hundreds of MB of third-party node_modules input source
    // maps and defer compiling client/SSR dynamic import targets until first
    // executed during `next dev`; production builds keep full maps and eager graphs.
    ...(process.env.NODE_ENV === "development"
      ? {
          turbopackInputSourceMaps: false,
          turbopackLazyDynamicImports: true,
          turbopackLazyDynamicImportsSSR: true,
        }
      : {}),
    // Size static-generation workers conservatively on developer laptops (instead
    // of spawning one worker per CPU core) and keep Turbopack's multi-GB build
    // disk cache opt-in locally (enabled in CI) so local `next build` never spikes RAM.
    memoryBasedWorkersCount: true,
    ...(!process.env.CI
      ? { cpus: Math.min(4, Math.max(2, Math.floor(os.cpus().length / 2))) }
      : {}),
    turbopackFileSystemCacheForBuild:
      process.env.TURBOPACK_BUILD_CACHE === "true" || Boolean(process.env.CI),
    // optimizeCss stays OFF: (1) crashes the Cloudflare/OpenNext bundle (unconditional
    // cpSync of .next/static/css, which Turbopack doesn't emit → ENOENT); (2) tested
    // on webpack it does NOT inline critical CSS (render-blocking <link>s remain) — no FCP benefit, only added critters risk.
    optimizePackageImports: [
      "mermaid",
      "react-syntax-highlighter",
      "@theexperiencecompany/gaia-icons/solid-rounded",
      "@heroui/react",
      "react-aria",
      "react-aria-components",
      "@tanstack/react-query",
      "recharts",
      "d3",
      "lucide-react",
      "@radix-ui/react-icons",
      "@radix-ui/react-visually-hidden",
      "date-fns",
      "lodash",
      "motion/react",
      "motion",
      "schema-dts",
    ],
  },
  images: {
    // The largest source image on the site is 2442px and no layout exceeds
    // 1920 CSS px; asking Cloudflare for 3840 upscaled files (500KB+) with no
    // visible gain on any viewport.
    deviceSizes: [640, 750, 828, 1080, 1200, 1920],
    qualities: IMAGE_QUALITIES,
    // Offload optimization to Cloudflare Image Resizing (/cdn-cgi/image/) via a
    // custom loader — edge-cached, off the worker. Requires Transformations enabled
    // on the zone; gated on the Cloudflare build (see image-loader.ts), else falls through to Next's built-in optimizer.
    ...(useCloudflareImageLoader
      ? { loader: "custom", loaderFile: "./image-loader.ts" }
      : {}),
    // Kept on: remote SVGs are relied upon (simpleicons.org logos, ProductHunt
    // featured.svg, integration icon URLs). Next serves remote SVGs with a
    // restrictive image-pipeline CSP, so this is scoped narrowly.
    dangerouslyAllowSVG: true,
    // Hardening required alongside dangerouslyAllowSVG: optimizer responses are
    // marked as downloads so a directly-navigated SVG can't execute as a live
    // document, and CSP blocks scripts/sandboxes it; <img> loads ignore Content-Disposition/CSP — only top-level navigation is affected.
    contentDispositionType: "attachment",
    contentSecurityPolicy: "default-src 'self'; script-src 'none'; sandbox;",
    minimumCacheTTL: 2_592_000, // 30 days — overrides short upstream Cache-Control (e.g. GitHub's 5 min)
    // Image sources are open-ended (OAuth avatars, LLM/backend integration icons,
    // Unsplash, map tiles), so the https host set can't be enumerated without
    // breaking images; http is dropped since every real source is https and plaintext fetches are an SSRF/mixed-content risk.
    remotePatterns: [
      {
        protocol: "https",
        hostname: "**",
      },
    ],
  },
  env: {
    NEXT_PUBLIC_API_BASE_URL: process.env.NEXT_PUBLIC_API_BASE_URL,
    // Named even when unset: only then is it inlined, and self-host code dropped from a hosted build.
    NEXT_PUBLIC_GAIA_SELFHOST: process.env.NEXT_PUBLIC_GAIA_SELFHOST ?? "",
  },
  // *.dev.tsx/*.dev.ts route only in development; production builds never
  // register them, so their pages/layouts/imports are absent from the build
  // graph entirely (no chunks, no compile time). Used by demo/debug routes under app/[locale]/dev/*.
  pageExtensions: [
    "js",
    "jsx",
    "mdx",
    "ts",
    "tsx",
    ...(process.env.NODE_ENV === "development" ? ["dev.ts", "dev.tsx"] : []),
  ],
  async headers() {
    // Next sends public pages s-maxage only; browsers need max-age and a validator.
    // Hosted public routes and home only: app routes stay private/no-store, and
    // self-host /signup renders live setup status (see src/lib/selfhost.ts).
    const isSelfhostWeb = process.env.NEXT_PUBLIC_GAIA_SELFHOST === "true";
    const publicHeaders = [
      {
        key: "Cache-Control",
        value: "public, max-age=0, s-maxage=60, stale-while-revalidate=86400",
      },
      { key: "Last-Modified", value: new Date().toUTCString() },
    ];
    const publicCacheRules = isSelfhostWeb
      ? []
      : [
          {
            source: `/:locale(de|es|fr|ja|ko|pt-br)?/(${publicSections().join("|")})/:path*`,
            headers: publicHeaders,
          },
          // An optional segment alone does not match "/", so the home page needs its own rule.
          { source: "/", headers: publicHeaders },
          {
            source: "/:locale(de|es|fr|ja|ko|pt-br)",
            headers: publicHeaders,
          },
        ];
    return [
      ...NEXT_SECURITY_HEADER_RULES,
      ...publicCacheRules,
      // /_next/static/*: intentionally NOT setting a custom Cache-Control here.
      // Next content-hashes chunk filenames in prod, so its default immutable
      // headers are correct; in dev, Turbopack reuses filenames across rebuilds, so a custom long-cache header would pin a stale bundle and break hot reloads.
      {
        source: "/images/(.*)",
        headers: [
          {
            key: "Cache-Control",
            value: "public, max-age=2592000, stale-while-revalidate=604800",
          },
        ],
      },
      {
        source: "/site.webmanifest",
        headers: [
          {
            key: "Cache-Control",
            value: "public, max-age=86400, stale-while-revalidate=604800",
          },
        ],
      },
    ];
  },
  async rewrites() {
    return [
      {
        source: "/sitemap.xml",
        destination: "/api/sitemap-xml",
      },
      // Markdown variant of a page for agents (src/app/md). A separate URL,
      // not Accept negotiation, because the edge cache does not key on Vary.
      {
        source: "/:path+.md",
        destination: "/md/:path+",
      },
      {
        source: "/ingest/static/:path*",
        destination: `${posthogAssetsHost}/static/:path*`,
      },
      {
        source: "/ingest/array/:path*",
        destination: `${posthogAssetsHost}/array/:path*`,
      },
      {
        source: "/ingest/:path*",
        destination: `${POSTHOG_HOST}/:path*`,
      },
      {
        source: "/ingest/flags",
        destination: `${POSTHOG_HOST}/flags`,
      },
    ];
  },
  // This is required to support PostHog trailing slash API requests
  skipTrailingSlashRedirect: true,
  // Consolidated near-duplicate pages 308-redirect to their canonical: the
  // pairs mirror the canonicalSlug/canonicalPath markers in public/data (see
  // canonical-redirects.mjs). Runs before routing/middleware, per locale prefix.
  async redirects() {
    return [
      ...expandCanonicalRedirects(),
      ...expandCanonicalRedirects(RETIRED_PAGE_PAIRS),
      ...vanityRedirects(),
      ...settingsRedirects(),
    ];
  },
};

const withMDX = createMDX({
  // Add markdown plugins here, as desired
});

const baseConfig = withNextIntl(withBundleAnalyzer(withMDX(nextConfig)));

// Skip Sentry's build-time config wrapper in `next dev`: dev doesn't upload
// source maps or need debugIds / route-manifest scanning / value-injection loaders.
export default process.env.NODE_ENV === "development"
  ? baseConfig
  : withSentryConfig(baseConfig, {
  // For all available options, see:
  // https://www.npmjs.com/package/@sentry/webpack-plugin#options

  org: "gaia-la",
  project: "gaia-frontend",
  // One release for the upload and for the events: the CI commit SHA.
  release: process.env.SENTRY_RELEASE
    ? { name: process.env.SENTRY_RELEASE }
    : undefined,

  // Only print logs for uploading source maps in CI
  silent: !process.env.CI,

  // For all available options, see:
  // https://docs.sentry.io/platforms/javascript/guides/nextjs/manual-setup/

  // Upload a larger set of source maps for prettier stack traces (increases build time)
  widenClientFileUpload: true,

  // Sentry uploads the maps but never deletes them: web-build.yml removes them
  // from the deployed .open-next tree, and the build checks after it read .next's.
  sourcemaps: {
    deleteSourcemapsAfterUpload: false,
  },

  // Uncomment to route Sentry requests through a Next.js rewrite to bypass
  // ad-blockers (raises server load/hosting cost); ensure the route doesn't collide with Next.js middleware or client-side error reporting fails.
  // tunnelRoute: "/monitoring",

  // Sentry's autoInstrument* flags only work under `webpack:` (unsupported with
  // Turbopack per deprecation warning); bundleSizeOptimizations.excludeTracing/
  // PerformanceMonitoring covers both bundlers instead.
  webpack: {
    autoInstrumentServerFunctions: false,
    autoInstrumentMiddleware: false,
    autoInstrumentAppDirectory: false,
    treeshake: {
      removeDebugLogging: true,
    },
  },

  // Strip unused Sentry features: excludeTracing kills the @opentelemetry +
  // @sentry/node-core + protobuf tracing chunk (~1.5MB raw server-side) — safe
  // since server Sentry isn't initialized (sentry.server.config.ts is empty); excludePerformanceMonitoring drops the rest of the perf SDK.
  bundleSizeOptimizations: {
    excludeDebugStatements: true,
    excludeReplayShadowDom: true,
    excludeReplayIframe: true,
    excludeReplayWorker: true,
    excludeTracing: true,
    excludePerformanceMonitoring: true,
  },
});
