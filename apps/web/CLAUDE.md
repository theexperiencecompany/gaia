# Web App (GAIA Frontend)

Next.js 16 frontend for GAIA — the proactive personal AI assistant. Handles the marketing site, authenticated app (chat, todos, calendar, workflows, integrations, etc.), and is what the Electron desktop app loads from heygaia.io.

## Key Commands

```bash
# Dev (Turbopack)
nx dev web          # or: pnpm dev (inside apps/web)

# Build
nx build web

# Lint (Biome)
nx lint web         # or: pnpm check
nx run web:lint:fix # or: pnpm fix

# Format
pnpm format         # inside apps/web

# Type-check
nx run web:type-check   # or: pnpm type

# Clean
nx clean web
```

Package manager is **pnpm**. Never use npm or yarn.

## Architecture

### Routing

All routes live under `src/app/[locale]/` — the locale segment is the top-level dynamic segment powering i18n.

Inside `[locale]/` there are two route groups:

- `(landing)` — public/marketing pages (homepage, pricing, blog, docs, download, login, signup, etc.)
- `(main)` — authenticated app (chat, dashboard, todos, calendar, goals, workflows, integrations, settings, etc.)

Each group has its own `layout.tsx`. The `[locale]/layout.tsx` is the root layout.

### Feature Modules

`src/features/` contains one folder per product feature (chat, todo, calendar, workflows, settings, integrations, etc.). Each feature typically contains:

```
src/features/<feature>/
  components/   — React components
  hooks/        — custom hooks
  api/          — API call functions
  types/        — feature-local types (only if not reusable elsewhere)
  utils/        — helpers
```

Do NOT generate barrel re-exports inside `src/features/` or `src/app/` — the `generate-barrels` script explicitly excludes them.

Do not reach into another feature's internals — consume only what a feature exposes. Logic lives in hooks, not components (see React Components below).

## React Components

Components render. Hooks think.

- **Named exports only.** No default exports for components, except `page.tsx`, which Next.js requires to default-export.
- A component holds layout, conditional rendering, and event wiring — nothing else. All data fetching, transformation, side effects, and business logic live in custom hooks (`src/hooks/` or `src/features/<feature>/hooks/`, prefixed `use`).
- Add `"use client"` **only** when the component uses browser APIs, event handlers, or hooks. Prefer Server Components; data-fetching belongs in Server Components, passed down as props.
- Type props with an `interface` directly above the component; destructure them in the signature as `}: Readonly<FooProps>) {`.
- Keep components under ~150 lines — split if larger.
- No prop drilling more than 2 levels — lift to Zustand or use composition.

## Debt Guardrails (web)

The repo-wide rules are in the root `CLAUDE.md` ("Debt Guardrails"). On the web, the `debt-review` skill looks hardest at these three things:

- **Render the server's decision; never re-derive it.** If the API decides something (which items were left out, an item's state label, whether quiet hours apply), the web reads a field the API sends. It never recomputes the decision, and it never keeps a mirror constant such as `EDITION_ROWS_SHOWN` or a copied state map. If the field is missing, add it to the API model.
- **No mirrors of server constants or enums.** Enums and limits come from `@shared/api/generated` (a `StrEnum` arrives as a literal union). A test that regex-parses Python source to keep two copies equal shows that one copy should not exist.
- **One test home per subject.** Each component has one test file. Mocks and fixtures come from shared factories, typed against the generated types. Never copy a `vi.mock` block or a partial fixture into a second file.

## API Layer

Never call `fetch` or `axios` directly from components or hooks.

- All HTTP calls go through `apiService` from `@/lib/api/service`. It handles auth headers, error extraction, toast notifications, and analytics automatically.
- Use `silent: true` on polling/background requests to suppress toasts.
- For SSE streaming, use `fetchEventSource` via the pattern established in `chatApi.ts` — do not hand-roll an `EventSource`.

```ts
// wrong
const res = await fetch("/api/todos");
// correct
const todos = await apiService.get<Todo[]>("/api/todos");
```

### API types are generated, never hand-written

Every request/response shape the backend owns comes from `@gaia/shared/api/generated` (`@shared/api/generated` under the web path alias):

```ts
import type { TodoListResponse, TodoResponse } from "@shared/api/generated";

const todos: TodoListResponse = await api.get("/api/v1/todos");
```

- Every Pydantic model is exported under its own name (`TodoResponse` is the class `TodoResponse`; a model used both as a request and a response comes as `WorkflowStepInput` / `WorkflowStepOutput`); `paths`/`operations` carry the per-route request and response types; `ErrorEnvelope` is the one error envelope (`{ message, code?, ... }` — narrow it with `getErrorMessage` / `getErrorCode` from `@/lib/api/errors`).
- Never declare an `interface`/`type` that mirrors a Pydantic model. `checks.mjs api-schema-types` (the CI `api-schema` lane) fails the file and names the generated type to import instead. A feature's type hub may re-export a generated type (`export type { TodoResponse } from "@shared/api/generated"`) or name it for its consumers (`export type Workflow = WorkflowWithIntegrations`); a client-side view model that genuinely differs gets a name that is not a schema name (`TriggerConfigDraft`, `AttachedFileData`).
- Changed a route or model? Run `mise api:types` (pre-push and CI fail on drift if you forget) and commit `apps/api/openapi.json` + `libs/shared/ts/src/api/generated/schema.d.ts`. CI regenerates and fails on drift.
- Generator traps: `dict[str, Any]` → `Record<string, unknown>` and `Any` → `unknown`; `datetime` → `string`; `X | None` → `X | null` on a required key, not an optional key; a `StrEnum` → a string-literal union (keep a `const` map when you need runtime values). A Pydantic field with a default becomes an optional key (`memories?:`) unless the model extends `ResponseModel` (`apps/api/app/schemas/common.py`) — fix that on the API side rather than guarding `undefined` in every consumer.

## Error Boundaries

- Every major feature area that renders independently should be wrapped in an `ErrorBoundary`.
- Use the shared one at `src/components/shared/ErrorBoundary.tsx` — do not create new ones. It catches rendering errors and reports to PostHog automatically.

## Analytics (PostHog)

Naming, identity and the no-PII rule are in the root `CLAUDE.md`. Web specifics:

- `track("domain:action", { ... })` from `src/lib/analytics.ts`, never `posthog.capture` (Biome blocks `posthog-js` imports elsewhere). Only web-owned catalog events with their exact props compile; add a new one as a `WebEvent` in `libs/shared/py/analytics/catalog/` and run `mise analytics:types`.
- Users are identified by the **backend user id** (`useFetchUser`), not the WorkOS id or email, so web events join the API's.
- Ingestion is proxied through `/ingest/*` so ad blockers cannot drop it; those rewrites follow `NEXT_PUBLIC_POSTHOG_HOST` (`next.config.mjs`), and `skipTrailingSlashRedirect: true` is required for it.
- Prefer capturing server-side when the backend already sees the action — a client capture is the one an ad blocker eats. Capture on success, not on click.

## State Management

Zustand (v5). Stores live in `src/stores/` and are named `use<Name>Store`.

Two patterns in use:

1. **Simple store** — `create<State>()(...)` with plain setters.
2. **Persisted store** — wraps with `persist` + `devtools` middleware (e.g. `composerStore`, keyed to `localStorage`).

Export named selectors from the store file (e.g. `useLayoutSidebar`) using `useShallow` for object selectors to avoid unnecessary re-renders.

Patterns that are not tool-enforced but required:

- **devtools action names** — pass a readable action name as the 3rd arg to every `set()` call (e.g. `set({ ... }, false, "updateTodo")`). This is what makes the Redux DevTools timeline legible.
- **partialize** — persisted stores must use a `partialize` function. Never persist derived or volatile state, only the minimal fields that must survive reload.
- **Optimistic mutations** — capture the current value, apply the change immediately, roll back to the captured value on error. Name the rollback `set()` accordingly (e.g. `"updateTodo/rollback"`).
- **Never store derived state.** If a value can be computed from existing state, compute it (`useMemo` for expensive derivations, inline for cheap ones). If two `set()` calls always change together, one of them is derived and should be removed.

Some stores (e.g. `chatStore`) hydrate from IndexedDB (Dexie) at module load time and sync via a `dbEventEmitter` — do not add server-side logic to those stores. React state and Zustand are not appropriate for large persistent datasets (e.g. message history) — that belongs in IndexedDB, synced back into the store via `dbEventEmitter`. Hydrate at module load, not in `useEffect`, to avoid flicker.

## Types

Types are split into three directories:

- `src/types/api/` — shapes returned directly from the backend API
- `src/types/features/` — domain/UI types (messages, todos, calendar, workflows, etc.)
- `src/types/shared/` — cross-cutting types used in multiple features (files, modals, content, search)

**Before creating a new type, search `src/types/` first.** Many common types already exist. Do not duplicate types.

## Styling

- TailwindCSS v4 (PostCSS plugin, not the Vite plugin).
- Use `tailwind-merge` (`twMerge`) to merge conditional class names; use `clsx` for conditionals.
- `tailwind-variants` (`tv()`) for variant-based component APIs; never `cva`.
- HeroUI and Radix UI are both present — prefer HeroUI for standard UI primitives before reaching for Radix directly.
- **Never use icon components as spinners** (e.g. `Loading02Icon` with `animate-spin`). Use `<MascotSpinner>` (`@/features/mascot/components/MascotSpinner`) where a page, panel or pop-up is empty until it loads (`size="inline"` in a list or card, `size="compact"` in a sidebar), `<Spinner>` from `@heroui/react` inside a button, row or chip, and `<Skeleton>` for content placeholders. Icon-based spinners look wrong and are not consistent with the design system.
- Use Framer Motion (`motion/react`) for transitions; `AnimatePresence` is required for exit animations.
- Design tokens, the chat tool-card contract, status colors, `cn()` / `tv()`, animation classes and easing live in **`DESIGN.md`** at the repo root — read it before writing UI, do not restate it here. Its **"How to write frontend code"** section is the one way to style a HeroUI component: a GAIA wrapper where one exists, layout classes, and the documented variants.

### HeroUI Components

Always use HeroUI over raw HTML or custom implementations. HeroUI handles accessibility, keyboard navigation, focus management, and theming for you. Only reach for raw HTML when there is no HeroUI equivalent. Everything imports from the one package, `@heroui/react` (v3, compound components). Docs: https://heroui.com/docs/react/getting-started.

| Need | HeroUI component (`@heroui/react`) | Never use |
|---|---|---|
| Button / icon button | `<GaiaButton variant=… onPress={…} isPending={…}>`, `<GaiaButton isIconOnly>` (`@/components/shared/GaiaButton`) | `<button>`, bare HeroUI `<Button>` |
| Clickable row or card | `<Press onPress={…}>` (`@/components/card-kit/press`), styled by its caller | `<button>` |
| Button that navigates | `<LinkButton href=… variant=…>` (`@/components/shared/LinkButton`) | `<a>` styled as a button |
| Link | `<Link>` (or Next.js `Link`) | `<a>` |
| Dropdown menu | `<Dropdown>` + `<Dropdown.Trigger>` + `<Dropdown.Popover>` + `<Menu>` / `<Menu.Item id textValue>` | Manual state + click-outside handler |
| Tooltip | `<Tooltip>` + `<Tooltip.Trigger>` + `<Tooltip.Content>` | Custom hover state |
| Modal / dialog | `<Modal>` + `<Modal.Backdrop>` / `<Modal.Container>` / `<Modal.Dialog>` + `Header` / `Body` / `Footer` | Custom overlay + z-index |
| Open/close state | `useOverlayState` | Hand-rolled `isOpen` booleans for overlays |
| Divider | `<Separator>` | `<hr>` |
| Loading spinner | `<MascotSpinner>` for an empty page or panel, `<Spinner>` inside a control or row | Icon with `animate-spin` |
| Skeleton placeholder | `<Skeleton>` | Custom shimmer div |
| Select / combobox | `<Select>` + `<Select.Trigger>` with `<GaiaSelectValue>` / `<Select.Popover>` + `<GaiaListBoxItem id textValue>`; `<ComboBox>` + `<ComboBoxInput>` | `<select>`, bare `Select.Value` / `ListBox.Item` |
| Input / textarea | `<TextField>` + `<Label>` + `<Input>` / `<TextArea>` + `<FieldError>` | `<input>` / `<textarea>` |
| Checkbox | `<Checkbox>` + `<Checkbox.Control>` + `<Checkbox.Indicator>` | `<input type="checkbox">` |
| Tabs | `<Tabs>` + `<Tabs.List>` / `<Tabs.Tab id>` / `<Tabs.Panel id>` | Manual active-tab state |
| Accordion | `<Accordion>` + `<Accordion.Item>` / `Heading` / `Trigger` / `Panel` | Manual expand state |

v3 has no `color` on Button (colour folds into `variant`), no `radius`, no `classNames` (style the sub-component's `className`), no `startContent`/`endContent` (icons are children), `onPress` not `onClick`, `isPending` not `isLoading`.

**`Dropdown.Trigger` rule** — `Dropdown.Trigger` is itself a pressable; put its content inside it (or a `<GaiaButton>`), never a raw `<button>` or `<div>` with its own click handler. Press events stop propagation by default, so no `stopPropagation` wrapper is needed.

**Raw `<button>` is a documented exception, never a default.** A raw `<button>` is allowed ONLY where `<GaiaButton>` provably cannot reproduce the required layout/styling without fighting the component. Every such instance must be listed here so the exception stays auditable:

- Clickable card/list-row/chip containers converted from `div[role="button"]` to raw `<button type="button">` during the React Doctor a11y sweep (calendar event bars/cards/rows, chat tool-card rows like Todo/Twitter sections, composer items like LockedToolItem/SlashCommandDropdown/SelectedReplyIndicator, HoloCard flip container) — HeroUI `<Button>` cannot reproduce these full-card layouts; the native element supplies click + Enter/Space semantics.
- Clickable rows/cards converted from `div onClick` for Sonar S1082 (click without keyboard support): landing demo rows (DemoSidebar integrations, DemoIntegrationsView, DemoTodosView, DummySlashCommandDropdown tools), the CLI install page's click-to-copy code block, and the WorkflowDraftCard body — same full-row layout constraint as above. Where the row also holds a HeroUI control, only the non-interactive part is the `<button>` and the control stays its sibling (never a button inside a button).
- Folded briefs and files that open on press: the brief letter card (`BriefCard`), the folded letter paper (`BriefLetter`), the editions settings cards (`BriefingEditionsSettings`) and the open area of `FileCard` — each is a whole card or a 3D paper stack whose hover and press move its parts, which `<GaiaButton>`'s fixed height, padding and fill cannot hold. `FileCard` keeps focus in the composer by preventing the mousedown default.

**Do not override HeroUI's look at the call site.** Colour, background, border colour, radius and padding come from the variants in `components/shared/` (DESIGN.md, "How to write frontend code"); a className or style on a HeroUI component carries layout only. A look with no variant gets one, added once, never a per-site class or a constant holding classes.

Two lint checks hold this, and each names the fix when it fails:

- `node scripts/ci/checks.mjs heroui-style-overrides` rejects a `className`/`style` on a HeroUI component or GAIA wrapper that sets colour, background, border colour, `rounded-*` or padding, written inline or held in a constant (same file or imported). There is no exception list.
- `node scripts/ci/checks.mjs heroui-usage` rejects v2 HeroUI APIs (`@heroui/<component>` imports, `isLoading`/`onClick`/`startContent`/`endContent`/`radius`/`color` on Button, `classNames`, `labelPlacement` as a prop, the v2 variant names, `useDisclosure`/`HeroUIProvider`), a self-closing `Switch` or `Checkbox`, and a bare `Button`, `Select.Value` or `ListBox.Item` where a GAIA wrapper replaces it.

`src/__tests__/css-token-completeness.test.ts` compiles `base.css` plus each area sheet and fails on any fallback-less `var(--x)` with no definition in both light and dark: a new token goes in `app/styles/tokens.css`; one HeroUI's react-aria layer sets inline is listed, with its source, in `HEROUI_RUNTIME_TOKENS`. `src/__tests__/tailwind-source-globs.test.ts` fails when `styles/generated/*.css` is stale (run `pnpm area-css`; the `area-css` commit hook (which also regenerates the logo tones) regenerates and stages them on every web or `libs/shared/ts` source change) or a page imports no area stylesheet or two. `base.css` takes its sources the same way, from what the root `not-found`, `global-error` and `layout` reach (`generated/base.css`), so no stylesheet holds a hand-written `@source` file list. The built worker is checked for the result, whatever built the lists: `tests/worker` (via `e2e.worker.config.ts`) loads the key pages and a URL no page answers, and fails on a rendered class that Tailwind compiles to a utility and no stylesheet on the page defines.

**The merge queue looks at every rendered screen** (`web-screens`): each page, menu, fold and window, light and dark, at computer and phone width, held to `tools/web-review/rules.mjs`. Run it here with `mise web:screens [--only /c,/todos]`. A look that breaks a rule on purpose goes in `allowed.mjs` with its reason; a window whose button does not say it opens one goes in `windows.mjs`; a bug the rules missed goes in `planted.mjs` first, red, then gets its rule.

**To compare a UI-heavy change with the version before it, run the whole-app visual review:** `mise web:visual:review <base-ref> [head-ref]` (head defaults to `HEAD`). It seeds one local API, production-builds both refs, screenshots every app route and UI state, and writes `review.html` with each diff. It wraps the review harness's `run.sh`, and needs the full stack (run it on the M4, not a throttled laptop).

**OpenUI components** must render **outside** the `imessage-bubble` wrapper, never inside it. Both use `bg-card`, so rendering inside makes them invisible against the bubble. See `apps/web/src/config/openui/CLAUDE.md` for the full OpenUI lifecycle and component checklist.

## i18n

`next-intl` v4 with the `[locale]` segment. Config lives in `src/i18n/`:

- `config.ts` — locale list (`en`, `es`, `fr`, `de`, `ja`, `ko`, `pt-br`) and `defaultLocale = "en"`
- `routing.ts` — `localePrefix: "as-needed"` (default locale has no prefix in URL)
- `request.ts` — server-side locale resolution passed to `createNextIntlPlugin`
- `navigation.ts` — locale-aware `Link`, `useRouter`, `usePathname` wrappers

**When to use `@/i18n/navigation` vs `next/navigation`:**

- **`@/i18n/navigation`** — only for SEO/landing/marketing pages under `(landing)/` that are crawled in multiple locales. These wrappers auto-prepend the locale prefix for non-default locales (e.g. `/fr/pricing`).
- **`next/navigation`** — for the authenticated app under `(main)/` (chat, onboarding, settings, todos, etc.). These routes are not indexed and always run in the default locale. Use `next/navigation` directly here — it's simpler and consistent with the rest of the app.

Use `loadFeatureTranslations` to lazy-load per-feature message files rather than bundling all translations upfront.

## Non-obvious Patterns

**Icons** — import from `@icons` (aliased to `@theexperiencecompany/gaia-icons/solid-rounded`). The alias is set in both `next.config.mjs` (webpack + turbopack) and `tsconfig.json`. To swap the icon variant globally, change the alias value in `next.config.mjs` — one place changes everything. Exception: use `ChevronRight` from `@/components/shared/icons` for chevron indicators — `@icons` does not have a chevron-right equivalent.

**Standalone output** — `output: "standalone"` is required by the Docker image (`apps/web/Dockerfile`). Do not remove it.

**Sentry** — auto-instrumentation is intentionally disabled (`autoInstrumentServerFunctions: false`, etc.) to prevent OpenTelemetry leaking into the bundle. Do not re-enable without checking bundle impact.

**OpenNext / Cloudflare** — `@opennextjs/cloudflare` is a dependency and `deploy`/`preview` scripts target Cloudflare Workers. The `cloudflare-env.d.ts` file is generated by `wrangler types`.

**PostHog proxy** — `/ingest/*` rewrites proxy analytics to PostHog. `skipTrailingSlashRedirect: true` is required for this.

**Console logs** — stripped in production builds (except `console.error`) via Next.js compiler config. Do not rely on `console.log` for production debugging.

**Icon paths** — `src/config/iconPaths.generated.ts` and `.json` are auto-generated by `scripts/extract-icon-paths.ts` (run as `prebuild`). Do not edit them manually.

**Bundle analysis** — run `ANALYZE=true pnpm build` to open the bundle analyzer.

**Self-host build** — `isSelfhostWeb()` (`src/lib/selfhost.ts`, reads `NEXT_PUBLIC_GAIA_SELFHOST`, baked into the self-host image) is the only build-time self-host switch. Queries on `/setup/*` stay `enabled: isSelfhostWeb()`, so a hosted build never calls them. The first-run wizard is `features/setup-wizard/` and reuses Settings → Providers & Tools (`features/settings/components/providers/`, `FeatureProviderPicker`) rather than its own pickers.

**Clipboard** — copy through `src/lib/clipboard.ts` (`copyText` / `copyWithFeedback`, which falls back to selecting the text over plain HTTP, e.g. `http://gaia.local`); never call `navigator.clipboard` directly.

## Code Rules

- No inline imports — all imports at the top of the file.
- Never use the `any` type.
- Tests are first-class: new features and refactors ship a test at the right tier; every bug ships a failing-then-passing test (see the repo root CLAUDE.md Testing section).
- **E2E is quality, not coverage.** `tests/**/*.e2e.ts` at the repo root is the e2e suite (read `.agents/skills/e2e/SKILL.md` before writing one). Add a test only for a user-visible regression or a release-critical flow; never port a spec that is red in Playwright, and never port harness, screenshot, build-output or infrastructure journeys — they keep their own harness. User flows are `agent.act` steps on a fresh per-test account, and every test ends in a locator assertion, which is the gate. The replay cache (`.e2e/cache`) is committed: re-record it locally when a flow's UI changes. The old integration-tool-chip computed-style check is a deliberate cut; its white-ring regression has no e2e replacement.
- **Do not run `nx build web` or `pnpm build`** unless explicitly asked — builds are slow and not needed during development.
- Biome handles both linting and formatting — do not add ESLint or Prettier config.
- Lint warnings are debt, not noise — fix each one in the change that surfaces it (decompose the over-complex function, name the empty block, drop the dead re-export). Never leave a Biome warning behind, downgrade a rule, or suppress what is fixable. A targeted `// biome-ignore` with a reason, or a file-scoped config override, is allowed ONLY when the warning is provably unfixable (e.g. an authed dynamic `<img>` next/image cannot optimize, an override stylesheet whose job is beating inline styles, re-exporting an external package's surface) — the justification must live at the suppression site.
- Strict TypeScript (`strict: true`). Path alias `@/` maps to `src/`.
- `@shared/*` maps to `libs/shared/ts/src/` for shared TypeScript utilities.

## This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` (resolved from this file's directory; in monorepos the `next` package may not be visible from the repo root) before writing any code. Heed deprecation notices.
