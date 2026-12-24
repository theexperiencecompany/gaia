import type { KnipConfig } from "knip";

// knip — TS/JS dead-code detection (scripts/dead-code-check.sh + CI, --strict). Only suppress
// when a symbol is genuinely consumed in a way knip can't trace; never add an entry to silence
// a real finding — delete unused code/deps instead. Every entry needs a one-line reason.
const config: KnipConfig = {
  // ─── Global: suppress exports/types for dynamically-consumed files ───
  // ignoreIssues is root-only (not valid at workspace level).
  ignoreIssues: {
    // macOS Finder-icon updater: execFile's the absolute, SIP-protected /usr/bin/osascript path
    // (never via $PATH, so it can't be repointed at a malicious binary). It's a runtime system
    // command, not an import — knip flags it "unresolved" only on the Linux CI runner.
    "apps/desktop/src/main/app-icon.ts": ["unresolved"],

    // OpenUI: components resolved by name via @openuidev/react-lang Renderer
    "apps/web/src/config/openui/components/**": ["exports", "types"],
    "apps/web/src/config/openui/genericLibrary.tsx": ["exports", "types"],

    // Tool/message registries: keys consumed via dynamic iteration
    "apps/web/src/config/registries/baseMessageRegistry.ts": [
      "exports",
      "types",
    ],

    // SEO programmatic routes: data consumed by [slug] generateStaticParams()
    "apps/web/src/features/alternatives/data/**": ["exports", "types"],
    "apps/web/src/features/comparisons/data/**": ["exports", "types"],
    "apps/web/src/features/glossary/data/**": ["exports", "types"],
    "apps/web/src/features/personas/data/**": ["exports", "types"],
    "apps/web/src/features/integrations/data/combosData.ts": [
      "exports",
      "types",
    ],

    // Calendar support modules live outside features/calendar/** (a parked, ignored feature)
    // but are consumed only by it; suppressed so the parked feature stays intact for
    // re-enablement. TODO(team): fold in with the calendar decision.
    "apps/web/src/stores/calendarStore.ts": ["exports", "types"],
    "apps/web/src/utils/calendar/**": ["exports", "types"],
    "apps/web/src/types/features/calendarTypes.ts": ["exports", "types"],

    // Mirrors the backend ActionStyle contract (apps/api/.../notification_models.py): members
    // like PRIMARY/SECONDARY may be unused in TS today but are valid API-serialized values,
    // so they must stay for correct deserialization.
    "libs/shared/ts/src/types/notification.ts": ["enumMembers"],

    // i18n: exports consumed by next-intl framework wiring
    "apps/web/src/i18n/**": ["exports", "types"],

    // Fonts: consumed in layout via CSS variable injection
    "apps/web/src/app/fonts/index.ts": ["exports"],

    // Generated API types (`mise api:types`): the whole surface is exported
    // for consumers to pick from; most of it is unused at any given moment.
    "libs/shared/ts/src/api/generated/index.ts": ["exports", "types"],

    // Auto-generated icon path data (DO NOT EDIT): the generator emits both
    // `iconPaths` and `getIconPaths`; only the latter is consumed.
    "apps/web/src/config/iconPaths.generated.ts": ["exports"],

    // Landing page demos: persona-specific demo data resolved by slug at runtime
    "apps/web/src/features/landing/components/demo/*-demo/*Constants*": [
      "exports",
    ],
    "apps/web/src/features/landing/components/demo/constants.ts": [
      "exports",
      "types",
    ],
    "apps/web/src/features/landing/components/demo/workflowsDemoData.tsx": [
      "exports",
      "types",
    ],
    "apps/web/src/features/landing/components/demo/todo-demo/*": ["exports"],
    "apps/web/src/features/landing/components/demo/workflow-demo/*": [
      "exports",
    ],
  },

  // Types/interfaces re-exported for consumers but only used in the same file
  ignoreExportsUsedInFile: {
    interface: true,
    type: true,
  },

  // Exclude non-app files from unused file detection
  ignore: [
    // The repo root is a uv workspace, so `uv run` materializes .venv/ here; vendored
    // site-packages ships thousands of JS bundles (litellm's Next.js chunks, cloudinary
    // widgets) that knip reads as project files. uv's inner .gitignore hides them; knip doesn't honor it.
    ".venv/**",
    ".venv311/**",

    // Wide-event conformance emitters: run as subprocesses from
    // scripts/ci/wide-event-conformance/run.py (python3/pnpm exec tsx), never
    // imported as modules — so knip reads them as unused files.
    "scripts/ci/wide-event-conformance/emit_typescript.ts",

    // Deploy workflow helper: run by node from web-build.yml, never imported.
    "scripts/ci/strip-source-maps.mjs",

    // Agent skill templates (not app code, used by Claude Code skill system)
    ".agents/skills/**",
    ".claude/skills/**",

    // "entire" checkpoint tooling: the editor-loaded OpenCode plugin, never
    // imported by the workspace.
    ".opencode/**",

    // Builtin docgen skill templates (.mjs/.typ/.py/.tex) are materialized into the agent
    // workspace and run by the skills' build.sh scripts (e.g. `node report.mjs`), never
    // imported as modules — so knip reads them as unused files.
    "apps/api/app/agents/skills/builtin/**",

    // Vendored edition-explorer templates: read by Python as text and inlined
    // into the headless-Chromium render document (editions/explorer_render.py),
    // never imported as JS modules — knip cannot see that consumption.
    "apps/api/app/services/briefing/editions/explorer/js/**",
    // The block plumbing those templates draw with: inlined into the same document the same way.
    "apps/api/app/services/briefing/editions/explorer/shell/**",

    // The edition reading-system rules: read by test_edition_reading_system.py and evaluated
    // in the rendered page through Playwright, never imported.
    "apps/api/tests/integration/render/edition_reading_rules.js",

    // Agent-lab sandbox files: read by agents_home.py render_vendored() and written
    // into every lab sandbox at setup, never imported — so knip reads them as unused files.
    "apps/api/app/services/agent_lab/*.js",

    // Parked: /calendar renders notFound() with its CalendarPage import commented out
    // (app/[locale]/(main)/calendar/page.tsx). Components stay intact for re-enablement.
    // TODO(team): re-enable the route or remove the feature.
    "apps/web/src/features/calendar/**",
    "apps/web/src/components/layout/sidebar/**/Calendar*.tsx",

    // Dev-only galleries/pages: *.dev.tsx are excluded from production builds
    // and exist for local component/tool exploration.
    "apps/web/src/app/**/dev/**",
    "apps/web/src/**/*.dev.tsx",

    // ErrorBoundary is reusable infra; its only current consumers are the dev
    // galleries above, so it reads as unused once those are ignored.
    "apps/web/src/components/shared/ErrorBoundary.tsx",

    // ToolCallsSection is consumed only by the /dev/tool-gallery page
    // (ignored above), so knip can't see the import. Kept for the gallery.
    "apps/web/src/features/chat/components/bubbles/bot/ToolCallsSection.tsx",

    // OpenUI playground + example DSLs are consumed only by the
    // /dev/openui-samples page (page.dev.tsx, ignored above), so knip can't
    // see the import. Kept for the dev gallery.
    "apps/web/src/features/chat/components/dev/OpenUIPlayground.tsx",
    // The palette tweaker: only /dev/theme mounts it.
    "apps/web/src/features/theme-tweaker/ThemeTweaker.tsx",
    "apps/web/src/config/openui/examples/index.ts",

    // The artifact playground and its sample programs, consumed only by the
    // /dev/artifacts page (page.dev.tsx, ignored above).
    "apps/web/src/features/artifacts/dev/**",

    // BuiltForEveryone: landing "positioning" section, parked — its dynamic
    // import and render are commented out in app/[locale]/(landing)/client.tsx.
    // Kept intact for re-enablement, not dead code.
    "apps/web/src/features/landing/components/sections/BuiltForEveryone.tsx",

    // Wake-word ("Hey GAIA"): recently merged, currently wired only into the
    // dev/wake-word gallery (ignored above). Work-in-progress, not dead.
    "apps/web/src/features/wake-word/**",

    // Date helpers consumed only by the parked calendar feature (ignored above).
    "apps/web/src/utils/date/dateTimeLocalUtils.ts",

    // One-shot maintenance scripts, not imported by app code.
    "apps/mobile/src/scripts/**",
    "docs/scripts/**",

    // Mintlify React snippets: consumed via `import` in .mdx files, which knip
    // cannot trace. These are legitimately used — knip has no MDX resolver.
    "docs/snippets/**",

    // Tailwind v4 entry: knip misreads the `@source` content globs as JS
    // imports. Tailwind scans these paths; they are not module imports.
    "apps/web/src/app/styles/*.css",

    // Hand-run migration and review scripts, not imported by app code.
    "tools/heroui-migration/**",
    "tools/web-review/**",
  ],

  // Binaries provided by monorepo root, mise, Nx, or pnpm scripts (not in each
  // package.json). Includes nx target names invoked as `nx run <target>`.
  ignoreBinaries: [
    "eas", // apps/mobile update: installed by mise at the version eas.json requires
    "tailscale", // apps/mobile start:dev: this computer's address for the phone
    // The e2e database helpers shell out to psql, which the CI test services
    // and a developer's Docker Postgres both provide.
    "psql",
    "wrangler",
    // shadow-utils on the self-host box: the CLI re-runs itself under the
    // docker group right after adding the user to it (packages/cli docker-group).
    "sg",
    // apt on the self-host box: the CLI asks it how big Docker's packages are
    // to show the download's total (packages/cli apt-activity).
    "apt-get",
    // avahi-utils on a Linux self-host box: the CLI checks that gaia.local is
    // announced over mDNS (packages/cli local-name).
    "avahi-resolve-host-name",
    // iproute2 on a Linux self-host box: the CLI reads the host's stable IPv6
    // address to announce gaia.local's AAAA record (packages/cli local-name-ipv6).
    "ip",
    // iproute2 on a Linux self-host box: the CLI asks it whether a port GAIA
    // needs is taken (packages/cli prerequisites).
    "ss",
    // procps, on every macOS and Linux box: the desktop probes under
    // verification/typescript/probes count and reap the child processes they started.
    "pgrep",
    "pkill",
    "biome",
    "clean",
    "check",
    "fix",
    "format",
    "type",
    "type-check",
    "deploy-commands",
    "mise",
    "python3",
    "python",
    "source-map-explorer",
    "android",
    "ios",
    "web",
    "eslint",
    "prettier",
    "vm_stat",
    "lsof",
    "netstat",
    "tasklist",
    "powershell",
    "iex",
    // uv / Python toolchain (provided by mise, not npm)
    "uv",
    "uvx",
    // Nx target names + build/dist scripts run via `nx run` / package scripts
    "build",
    "dev",
    "dist",
    "dist:mac",
    "dist:win",
    "dist:linux",
    "lint",
    "lint:fix",
    "tsc",
    "tsx",
    "diff",
    // Linux desktop protocol registration: runtime shell commands invoked via
    // spawnSync in apps/desktop/src/main/protocol.ts (no npm package).
    "update-desktop-database",
    "xdg-mime",
  ],

  // ─── Workspace definitions ───────────────────────────────────────────
  workspaces: {
    // ── Root ──────────────────────────────────────────────────────────
    ".": {
      // The OpenUI prompt generator: run by checks.mjs openui-prompts through `pnpm exec tsx`, a
      // subprocess knip can't trace. An entry, not an ignore, so the specs it imports count as used.
      entry: [
        "scripts/openui/generate-prompts.ts",
        // The e2e config and its specs are launched by the runner, never imported.
        "e2e.config.ts",
        "e2e.explore.config.ts",
        "e2e.selfhost.config.ts",
        "e2e.worker.config.ts",
        "e2e.mobile.config.ts",
        "tests/**/*.e2e.ts",
      ],
      ignoreDependencies: [
        // Spawned by scripts/ts/type-check.mjs at runtime. knip only traces
        // imports, so a compiler invoked through spawnSync reads as unused.
        "tsrs",
        // Hoisted for React Native / Expo resolution
        "@react-navigation/native",
        "@react-navigation/native-stack",
        "@swc/helpers",
        // React/ReactDOM are peer deps consumed by all workspaces
        "react",
        "react-dom",
        // Peer dependency of @testing-library/react v16 (it no longer bundles
        // the DOM adapter); required at install time but never imported directly.
        "@testing-library/dom",
        // Imported by scripts/ci/lib/bots-facts.mjs (the bots evlog-map AST
        // scanner). Declared in apps/mobile + apps/web; resolved here via
        // pnpm workspace hoisting, so knip reads them as unlisted at the root.
        "@babel/parser",
        "@babel/traverse",
        // Run as a binary from node_modules/.bin by
        // scripts/ci/checks.mjs duplication, so knip can't see the usage.
        "jscpd",
        // Imported by scripts/openui/generate-prompts.ts (the OpenUI prompt
        // codegen). Declared in apps/web; resolved here via pnpm workspace
        // hoisting, so knip reads them as unlisted at the root.
        "@openuidev/react-lang",
        "@openuidev/react-ui",
      ],
    },

    // ── Web App ──────────────────────────────────────────────────────
    "apps/web": {
      entry: [
        // Next.js App Router conventions
        "src/app/**/page.{ts,tsx}",
        "src/app/**/layout.{ts,tsx}",
        "src/app/**/loading.{ts,tsx}",
        "src/app/**/error.{ts,tsx}",
        "src/app/**/not-found.{ts,tsx}",
        "src/app/**/template.{ts,tsx}",
        "src/app/**/default.{ts,tsx}",
        "src/app/**/route.{ts,tsx}",
        "src/app/**/middleware.{ts,tsx}",
        "src/middleware.{ts,tsx}",
        "src/app/**/opengraph-image.{ts,tsx}",
        "src/app/**/twitter-image.{ts,tsx}",
        "src/app/**/sitemap.{ts,tsx}",
        "src/app/**/robots.{ts,tsx}",
        "src/app/**/manifest.{ts,tsx}",
        "src/app/api/**/*.{ts,tsx}",
        // Global styles (Tailwind entry)
        "src/app/styles/*.css",
        // next.config
        "next.config.mjs",
        "open-next.config.ts",
      ],
      project: ["src/**/*.{ts,tsx}", "!src/**/*.test.{ts,tsx}"],

      // Path aliases to the local icon barrel and card kit, not npm packages.
      paths: {
        "@icons": ["src/components/shared/icons.tsx"],
        "@card-kit": ["src/components/card-kit/index.tsx"],
        "@card-kit/*": ["src/components/card-kit/*"],
      },
      // A Turbopack alias pattern in next.config.mjs, read as an import.
      ignoreUnresolved: ["./src/components/card-kit/*"],

      // Shadcn/Radix primitives live here and are resolved dynamically; their
      // exports/deps (radix, etc.) are consumed only inside this directory.
      ignore: ["src/components/ui/**"],

      ignoreDependencies: [
        // Spawned by the cf:build shell script; knip only traces imports.
        "@opennextjs/cloudflare",
        // Path alias, not a package (see paths above).
        "@icons",
        // HeroUI ships per-component subpackages pulled in transitively.
        "@heroui/.*",
        // Next.js image optimization (implicitly required, no direct import)
        "sharp",
        // Used by SWC compilation (no direct import in source)
        "@swc-node/register",
        "@swc/core",
        // Radix primitives consumed only inside src/components/ui/** (ignored above).
        "@radix-ui/.*",
        // CSS imported via subpath ("katex/dist/katex.min.css"); katex is a
        // transitive dep of rehype-katex, knip can't resolve the CSS subpath.
        "katex",

        // Consumed only inside knip-ignored directories (calendar feature,
        // components/ui, wake-word, web scripts) — real usage knip can't see.
        "react-day-picker", // calendar + components/ui/calendar.tsx
        "chrono-node", // calendar natural-language date parsing
        "little-date", // calendar date formatting
        "tinycolor2", // calendar event text contrast
        "@types/tinycolor2",
        "input-otp", // components/ui/input-otp.tsx
        "react-twemoji", // emoji rendering in ignored UI
        "@types/react-twemoji", // type stub for react-twemoji
        "@gaia/wake-word", // wake-word feature (ignored, WIP)
        "onnxruntime-web", // wake-word ONNX runtime (dynamic/worklet load)
        "glob", // used in apps/web/scripts/** (ignored)

        // Referenced in config / type augmentation, not via a normal import.
        "@react-types/shared", // `declare module` augmentation in HeroUIProvider

        // Next.js CSS inliner — optimizeCss is disabled in next.config.mjs, so
        // nothing imports it directly, but it stays a managed Next dependency.
        "critters",
      ],
    },

    // ── Desktop App ──────────────────────────────────────────────────
    "apps/desktop": {
      // mac-sign.cjs is the electron-builder `afterSign` hook
      // (electron-builder.yml), invoked by the packager — not imported as a
      // module, so knip can't trace it.
      entry: [
        "electron.vite.config.ts",
        "src/**/*.{ts,tsx}",
        "scripts/mac-sign.cjs",
      ],
      ignoreDependencies: [
        // Bundled into out/ by electron-vite at build time, so it's not a runtime dependency
        // electron-builder should pack into the asar (declaring it breaks packaging: libs/shared/ts
        // is outside apps/desktop). Same handling as apps/web and apps/mobile.
        "@gaia/shared",
        // bridge-core (bundled from @gaia/shared source via the vite alias) imports
        // these; electron-vite bundles them into out/ — no src file imports them
        // directly, so knip can't trace them.
        "@modelcontextprotocol/sdk",
        "ws",
        "zod",
        "@types/ws",
      ],
      // An execFile() argument, not a module: app-icon.ts hardcodes the absolute, SIP-protected
      // macOS binary path so it's never resolved via $PATH. knip probes the filesystem, so it
      // resolves on a Mac and is "unresolved" on the Linux CI runner.
      ignoreUnresolved: ["/usr/bin/osascript"],
    },

    // ── Mobile App ───────────────────────────────────────────────────
    "apps/mobile": {
      entry: [
        "metro.config.js",
        "vitest.config.ts",
        // Stand-ins the vitest config names as aliases, never by import.
        "test/stubs/*.tsx",
        // `pnpm test:server`: a mode knip does not evaluate.
        "test/server/*.{ts,tsx}",
        "src/**/*.{ts,tsx}",
        "app/**/*.{ts,tsx}",
      ],
      // Tests are not live references — see apps/bots note.
      project: ["**/*.{ts,tsx}", "!src/**/*.test.ts"],
      ignoreDependencies: [
        "metro-minify-terser",
        // Metro/Expo build config deps (used in metro.config.js / app.json).
        "@expo/metro-config",
        "expo-dev-client",
        "expo-updates",
        // Expo plugins (consumed in app.json/app.config.js, not imported)
        "expo-auth-session",
        "expo-blur",
        // Workspace package + UI deps resolved via pnpm workspace hoisting.
        "@gaia/shared",
        "class-variance-authority",
        // In the native build ahead of the screens that use it; drop once one imports it.
        "react-native-keyboard-controller",
        // React Native CLI — invoked as a binary by Expo/RN tooling.
        "@react-native-community/cli",
      ],
    },

    // ── Bots (umbrella) ──────────────────────────────────────────────
    "apps/bots": {
      // Exclude tests from the reference graph: code reachable ONLY from a
      // test is dead production code and must be flagged (knip's vitest
      // plugin would otherwise register *.test.ts as live entry points).
      project: ["**/*.ts", "!**/__tests__/**", "!**/*.test.ts"],
      ignoreDependencies: [
        "@gaia/bot-discord",
        "@gaia/bot-imessage",
        "@gaia/bot-slack",
        "@gaia/bot-telegram",
        "@gaia/bot-whatsapp",
        // Test-only: `vi.mock(...)` in __tests__ must resolve the same module id the bot
        // source imports, which the isolated linker requires apps/bots to declare; tests are
        // excluded from the reference graph above, so knip can't see that use.
        "amqplib",
        "grammy",
        "@grammyjs/runner",
      ],
    },

    // ── iMessage bot ─────────────────────────────────────────────────
    // Photon SDK's gRPC transport calls import.meta.resolve() on these at runtime, so they
    // must ship even though no source file imports them — knip can't see a runtime-only resolve.
    "apps/bots/imessage": {
      project: ["**/*.ts", "!**/__tests__/**", "!**/*.test.ts"],
      ignoreDependencies: ["@grpc/grpc-js", "nice-grpc", "nice-grpc-common"],
    },

    // ── Usercontent Worker (*.heygaia.link) ─────────────────────────
    "apps/usercontent-worker": {
      entry: ["src/index.ts"],
      // Tests are not live references — see apps/bots note.
      project: ["src/**/*.ts", "!src/**/*.test.ts"],
      // Pins the node types vitest and wrangler peer on to the workspace's 24.x, not the newest.
      ignoreDependencies: ["@types/node"],
    },

    // ── CLI Package ──────────────────────────────────────────────────
    "packages/cli": {
      // scripts/: generators run from package.json (bake:logo), not imported.
      entry: [
        "src/index.{ts,tsx}",
        "src/commands/**/*.{ts,tsx}",
        "scripts/*.mjs",
      ],
      // Tests are not live references — see apps/bots note.
      project: [
        "src/**/*.{ts,tsx}",
        "!src/**/*.test.{ts,tsx}",
        "!**/__tests__/**",
      ],
      // Peer type package for react-dom (pulled in transitively by Ink/React). The
      // bridge-core source is inlined by the esbuild alias plugin with `packages:
      // "external"`, so the published CLI needs these in its own node_modules though nothing imports them directly.
      ignoreDependencies: [
        "@types/react-dom",
        "@modelcontextprotocol/sdk",
        "ws",
        "zod",
        "@types/ws",
      ],
    },

    // ── Shared TS Library ────────────────────────────────────────────
    "libs/shared/ts": {
      entry: ["src/index.ts"],
      // Tests are not live references — see apps/bots note.
      project: ["src/**/*.{ts,tsx}", "!src/**/*.test.ts", "!**/__tests__/**"],
      // The cards' two aliases are each app's own; web's stand for both here.
      paths: {
        "@icons": ["../../../apps/web/src/components/shared/icons.tsx"],
        "@card-kit": ["../../../apps/web/src/components/card-kit/index.tsx"],
        "@card-kit/*": ["../../../apps/web/src/components/card-kit/*"],
      },
      includeEntryExports: false, // library exports consumed by other workspaces
      // Optional peer: zustand is a peerDependency consumed by importing apps.
      ignoreDependencies: ["zustand"],
    },

    // ── Artifact Library ─────────────────────────────────────────────
    "libs/artifacts": {
      // Every module is a package export ("./*"), read by apps/web, scripts/openui and the validator.
      entry: ["src/*.ts"],
      project: ["src/**/*.ts", "!src/**/*.test.ts"],
      includeEntryExports: false,
      // Peers of @openuidev/react-ui that the validator bundle inlines; nothing imports them directly.
      ignoreDependencies: ["react", "react-dom"],
    },

    // ── TLA-ts models ────────────────────────────────────────────────
    "verification/typescript": {
      entry: [
        // The tla CLI loads each model by glob and calls its exported actions and invariants.
        "**/*.tla.ts",
        // check.sh names it in `node --import`, and knip reads no shell script.
        "loader/register.mjs",
        // Probes and bug repros are run by hand with node (their header names the command).
        "**/*.probe.mts",
        "**/*.repro.mts",
        // loader/register.mjs serves each stand-in to GAIA code by file path, not by import.
        "shims/*.ts",
      ],
      // check.sh runs its cli.js by path.
      ignoreDependencies: ["tla"],
      includeEntryExports: false,
    },

    // ── Wake-word Library ────────────────────────────────────────────
    "libs/wake-word": {
      entry: ["src/index.ts"],
      ignoreDependencies: [
        // Audio capture used by the React Native build path.
        "react-native-live-audio-stream",
        // Optional peers resolved by the consuming app (web vs native).
        "onnxruntime-react-native",
        "onnxruntime-web",
        "react-native",
      ],
    },
  },
};

export default config;
