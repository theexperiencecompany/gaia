import { availableParallelism } from "node:os";
import path from "node:path";
import { configDefaults, defineConfig } from "vitest/config";

// Every co-located test under src/, not just src/__tests__: narrow globs silently
// drop any test placed next to its module (it never runs and nothing tells you).
const TESTS = ["src/**/*.test.ts", "src/**/*.test.tsx"];

// Tests a VM context cannot run: they redefine window or location, load a native
// module (Tailwind) or a module hook, or compare an error's class across realms.
const OWN_PROCESS_TESTS = [
  "src/__tests__/area-css-shared-sources.test.ts",
  "src/__tests__/chat-chart-palette.test.tsx",
  "src/__tests__/content-css-size.test.ts",
  "src/__tests__/css-token-completeness.test.ts",
  "src/__tests__/edge-worker.test.ts",
  "src/__tests__/genericLibrary.test.ts",
  "src/__tests__/lazy-mention-editor-prefetch.test.ts",
  "src/__tests__/maintenance-screen.test.tsx",
  "src/__tests__/route-error-recovery.test.tsx",
  "src/__tests__/short-link-owner-chrome.test.tsx",
  "src/__tests__/tailwind-source-globs.test.ts",
  "src/__tests__/tooltip-parity.test.ts",
  "src/__tests__/unstyled-utilities.test.ts",
  "src/app/api/public-pages/revalidate/route.test.ts",
  "src/components/shared/HydrateOnVisible.test.tsx",
  "src/features/artifacts/openui/components/HtmlArtifact.test.tsx",
  "src/features/artifacts/openui/components/data.test.tsx",
  "src/features/chat/api/chatApi.events.test.ts",
  "src/features/auth/components/SignInCard.test.tsx",
  "src/features/connected-apps/components/ConsentForm.test.tsx",
  "src/lib/api/server.test.ts",
];

// Agents run suites side by side on one laptop, so one run leaves cores and memory free.
const MAX_WORKERS = 4;

export default defineConfig({
  esbuild: {
    jsx: "automatic",
    jsxImportSource: "react",
  },
  test: {
    // Node frees a finished file's memory only near its heap limit, which it sizes to the
    // machine: gigabytes. A worker needs about 250 MB, so one that outgrows this has a leak.
    execArgv: ["--max-old-space-size=512"],
    maxWorkers: process.env.CI
      ? Math.min(MAX_WORKERS, availableParallelism())
      : Math.min(MAX_WORKERS, Math.max(availableParallelism() - 1, 1)),
    // Per project: parallel nx test tasks sharing the root cache race to clear it (ENOTEMPTY).
    fsModuleCachePath: "node_modules/.vitest-cache",
    // A VM context per file reuses the process and its compiled modules: 80 s for a
    // suite that took 290-480 s with a fresh process per file on a CI runner.
    projects: [
      {
        extends: true,
        test: {
          name: "vm",
          pool: "vmForks",
          include: TESTS,
          exclude: [...configDefaults.exclude, ...OWN_PROCESS_TESTS],
        },
      },
      {
        extends: true,
        test: { name: "process", pool: "forks", include: OWN_PROCESS_TESTS },
      },
    ],
    // The icon barrel is 5,000+ files, loaded again for every jsdom test file;
    // pre-bundled it is one. Client only: bundling it for node splits next-intl.
    deps: {
      optimizer: {
        client: {
          enabled: true,
          include: ["@theexperiencecompany/gaia-icons/solid-rounded"],
        },
      },
    },
    globals: true,
    environment: "node",
    // One box, eight neighbouring lanes: tests at tens of ms idle cross 5s
    // under load. 20s still fails a real hang.
    testTimeout: 20_000,
    // Some set up by loading the whole Next config, which takes over 10s on a busy machine.
    hookTimeout: 60_000,
    setupFiles: ["./vitest.setup.ts"],
    reporters: ["verbose"],
    // NEXT_PUBLIC_API_BASE_URL: the api client validates it at module load.
    // NODE_ENV is pinned because nx's run-commands executor injects production,
    // which flips app code that skips animation/pacing under test.
    env: {
      NEXT_PUBLIC_API_BASE_URL: "http://localhost:8000",
      NODE_ENV: "test",
    },
    server: {
      deps: {
        // ESM packages importing extensionless specifiers ("./library",
        // next-intl's "next/navigation") resolve only when vite inlines them
        inline: ["@openuidev/react-lang", "@openuidev/react-ui", "next-intl"],
      },
    },
  },
  resolve: {
    // Mirror the path aliases declared in tsconfig.json so component modules
    // (which import "@icons" / "@shared/*") resolve under vitest.
    alias: {
      "@": path.resolve(__dirname, "src"),
      "@card-kit": path.resolve(__dirname, "src/components/card-kit"),
      // The package specifier, as in next.config: a path into dist skips the
      // pre-bundled barrel above and loads its 5,000 modules in every test file.
      "@icons": "@theexperiencecompany/gaia-icons/solid-rounded",
      "@shared-assets": path.resolve(__dirname, "../../libs/shared/assets"),
      "@shared": path.resolve(__dirname, "../../libs/shared/ts/src"),
      // Tests render server modules outside Next's react-server build, where the
      // marker resolves to its no-op entry; Next's own build still enforces it.
      "server-only": path.resolve(
        __dirname,
        "node_modules/server-only/empty.js",
      ),
    },
    // Support extensionless imports inside ESM packages
    extensions: [".mjs", ".js", ".ts", ".jsx", ".tsx", ".json"],
  },
});
