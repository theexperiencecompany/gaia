---
version: alpha
name: GAIA Design System
description: Dark-first, flat, single-accent visual language for GAIA — a proactive personal AI assistant. Depth comes from layered backgrounds, not borders.

colors:
  # Brand
  primary: "#00bbff"
  primary-foreground: "#000000"
  page: "#111111"
  sidebar: "#1a1a1a"
  selection-bg: "#00364b"
  selection-fg: "#00bbff"

  # Neutral (Zinc scale — dark surfaces and text)
  neutral-100: "#f4f4f5"
  neutral-200: "#e4e4e7"
  neutral-300: "#d4d4d8"
  neutral-400: "#a1a1aa"
  neutral-700: "#3f3f46"
  neutral-800: "#27272a"
  neutral-900: "#18181b"

  # Surfaces (semantic — auto-switch dark/light via CSS variables)
  surface: "#030711"
  on-surface: "#e1e7ef"
  surface-accent: "#1d293a"
  border: "#1d293a"

  # Status (always rendered with /10 opacity background, full color text)
  success: "#34d399"
  warning: "#fbbf24"
  error: "#f87171"
  info: "#60a5fa"
  destructive: "#7f1d1d"
  priority-high: "#ef4444"
  priority-medium: "#eab308"
  priority-low: "#3b82f6"

typography:
  display:
    fontFamily: PP Editorial New
    fontSize: 48px
    fontWeight: 200
    lineHeight: 1.1
    letterSpacing: -0.02em
  headline-lg:
    fontFamily: Inter
    fontSize: 30px
    fontWeight: 700
    lineHeight: 1.2
  headline-md:
    fontFamily: Inter
    fontSize: 24px
    fontWeight: 700
    lineHeight: 1.25
  headline-sm:
    fontFamily: Inter
    fontSize: 20px
    fontWeight: 700
    lineHeight: 1.3
  title-lg:
    fontFamily: Inter
    fontSize: 18px
    fontWeight: 700
    lineHeight: 1.4
  title-md:
    fontFamily: Inter
    fontSize: 16px
    fontWeight: 600
    lineHeight: 1.4
  title-sm:
    fontFamily: Inter
    fontSize: 14px
    fontWeight: 600
    lineHeight: 1.4
  body-md:
    fontFamily: Inter
    fontSize: 16px
    fontWeight: 400
    lineHeight: 1.5
  body-sm:
    fontFamily: Inter
    fontSize: 14px
    fontWeight: 400
    lineHeight: 1.5
  body-xs:
    fontFamily: Inter
    fontSize: 12px
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: Inter
    fontSize: 12px
    fontWeight: 500
    lineHeight: 1.4
    letterSpacing: 0.05em
  code:
    fontFamily: Anonymous Pro
    fontSize: 14px
    fontWeight: 400
    lineHeight: 1.5

rounded:
  none: 0px
  sm: 6px
  md: 8px
  lg: 12px
  xl: 16px
  xxl: 24px
  full: 9999px

spacing:
  none: 0px
  xs: 4px
  sm: 8px
  md: 12px
  lg: 16px
  xl: 24px
  xxl: 32px
  gutter: 16px

components:
  card-outer:
    backgroundColor: "{colors.neutral-800}"
    rounded: "{rounded.xl}"
    padding: "{spacing.lg}"
  card-inner:
    backgroundColor: "{colors.neutral-900}"
    rounded: "{rounded.xl}"
    padding: "{spacing.md}"
  card-glass:
    backgroundColor: "{colors.neutral-800}"
    rounded: "{rounded.xl}"
    padding: "{spacing.lg}"
  card-hoverable:
    backgroundColor: "{colors.neutral-800}"
    rounded: "{rounded.xl}"
    padding: "{spacing.lg}"
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.primary-foreground}"
    rounded: "{rounded.md}"
    padding: "{spacing.md}"
    height: 36px
  button-primary-hover:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.primary-foreground}"
  button-secondary:
    backgroundColor: "{colors.neutral-800}"
    textColor: "{colors.neutral-100}"
    rounded: "{rounded.md}"
    padding: "{spacing.md}"
  button-ghost:
    backgroundColor: "{colors.neutral-800}"
    textColor: "{colors.neutral-200}"
    rounded: "{rounded.md}"
    padding: "{spacing.md}"
  button-destructive:
    backgroundColor: "{colors.destructive}"
    textColor: "{colors.neutral-100}"
    rounded: "{rounded.md}"
  input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.on-surface}"
    rounded: "{rounded.md}"
    padding: "{spacing.md}"
    height: 36px
  input-error:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.on-surface}"
    rounded: "{rounded.md}"
  chip-status-success:
    backgroundColor: "{colors.neutral-900}"
    textColor: "{colors.success}"
    rounded: "{rounded.full}"
  chip-status-warning:
    backgroundColor: "{colors.neutral-900}"
    textColor: "{colors.warning}"
    rounded: "{rounded.full}"
  chip-status-error:
    backgroundColor: "{colors.neutral-900}"
    textColor: "{colors.error}"
    rounded: "{rounded.full}"
  chip-status-info:
    backgroundColor: "{colors.neutral-900}"
    textColor: "{colors.info}"
    rounded: "{rounded.full}"
  chip-status-pending:
    backgroundColor: "{colors.neutral-700}"
    textColor: "{colors.neutral-300}"
    rounded: "{rounded.full}"
  chip-priority-high:
    backgroundColor: "{colors.neutral-900}"
    textColor: "{colors.priority-high}"
    rounded: "{rounded.full}"
  chip-priority-medium:
    backgroundColor: "{colors.neutral-900}"
    textColor: "{colors.priority-medium}"
    rounded: "{rounded.full}"
  chip-priority-low:
    backgroundColor: "{colors.neutral-900}"
    textColor: "{colors.priority-low}"
    rounded: "{rounded.full}"
  tooltip:
    backgroundColor: "{colors.neutral-900}"
    textColor: "{colors.neutral-100}"
    rounded: "{rounded.md}"
  toast:
    backgroundColor: "{colors.neutral-800}"
    textColor: "{colors.neutral-100}"
    rounded: "{rounded.lg}"
  app-shell:
    backgroundColor: "{colors.page}"
    textColor: "{colors.neutral-100}"
  sidebar:
    backgroundColor: "{colors.sidebar}"
    textColor: "{colors.neutral-200}"
  text-selection:
    backgroundColor: "{colors.selection-bg}"
    textColor: "{colors.selection-fg}"
  text-body:
    backgroundColor: "{colors.neutral-900}"
    textColor: "{colors.neutral-400}"
  divider:
    backgroundColor: "{colors.surface-accent}"
    height: 1px
  border-subtle:
    backgroundColor: "{colors.border}"
    height: 1px
---

# GAIA Design System

The visual language for building any UI in this codebase. Tokens, patterns, and rules — not component internals or workflows.

> **Parsed by docs:** This file is the source of truth for [`docs/design-system.mdx`](docs/design-system.mdx), rendered at [docs.heygaia.io/design-system](https://docs.heygaia.io/design-system). When updating tokens here, keep that page in sync.

**Related files:**
- Token source: `apps/web/src/app/styles/tokens.css` (GAIA's values under HeroUI's token names, and the `--gaia-*` control dimensions), `theme.css` (fonts, brand colours, animations), `gaia.css` (the `gaia` layer: v2's look on HeroUI's components)
- Claude design rules: `apps/web/CLAUDE.md` (behavioral) + this file (tokens)
- Visual docs: `docs/design-system.mdx` → renders this file as a style guide
- Chat bubble & tool-card design: `apps/web/src/features/chat/components/bubbles/bot/CLAUDE.md`
- OpenUI system guide: `apps/web/src/config/openui/CLAUDE.md`

## Overview

GAIA is a proactive personal AI assistant. The interface should feel calm, confident, and dense without being cluttered — closer to a power tool than a consumer app. Five principles drive every decision:

- **Dark-first.** The primary experience is dark mode (`bg-page` #111111). Light mode is supported via CSS variables but is secondary.
- **Flat depth.** Depth comes from layered backgrounds (`neutral-800` → `neutral-900`), never borders or outlines.
- **Single accent.** One primary action color (`#00bbff`, brand cyan). Everything else is a neutral role.
- **Borderless cards.** Data cards use background-only separation — no border, ring, or outline anywhere in the card tree.
- **Subtle motion.** Animations are functional (entrance, exit, state change), not decorative.

## Colors

The palette is rooted in a deep neutral foundation, with a single saturated cyan as the only accent. Status colors are reserved for system feedback and always render at `/10` opacity backgrounds with full-color text.

- **Primary (`#00bbff`):** Saturated cyan used exclusively for the primary action per screen — CTAs, the user chat bubble, selection highlight, and links.
- **Neutral (Zinc scale `#f4f4f5` → `#18181b`):** All non-accent UI. Cards layer `neutral-800` (outer) over `neutral-900` (inner) to create depth without borders.
- **Surfaces (semantic):** `surface` and `on-surface` are paired tokens that auto-switch between light and dark via CSS variables. Use them on layout chrome (page backgrounds, app shell), not on cards.
- **Status (`success`, `warning`, `error`, `info`):** Always paired as `<color>/10` background + full `<color>` text. Never solid status backgrounds.
- **Priority (high/medium/red, yellow, blue):** Reserved for task and todo priority indicators.

### Brand Tokens (CSS variables)

| Token | Value | Use |
|---|---|---|
| `--color-primary` | `#00bbff` | CTAs, user bubble, selection, links |
| `--color-primary-foreground` | `#000000` | Text on primary backgrounds |

### Semantic Variables (Shadcn / Radix)

Use on layout surfaces and standard components. Switch automatically between light and dark.

| Variable | Light | Dark |
|---|---|---|
| `--background` | `hsl(0 0% 100%)` | `hsl(224 71% 4%)` |
| `--foreground` | `hsl(222.2 47.4% 11.2%)` | `hsl(213 31% 91%)` |
| `--muted` | `hsl(210 40% 96.1%)` | `hsl(223 47% 11%)` |
| `--muted-foreground` | `hsl(215.4 16.3% 46.9%)` | `hsl(215.4 16.3% 56.9%)` |
| `--accent` | `hsl(210 40% 96.1%)` | `hsl(216 34% 17%)` |
| `--border` | `hsl(214.3 31.8% 91.4%)` | `hsl(216 34% 17%)` |
| `--ring` | `hsl(215 20.2% 65.1%)` | `hsl(216 34% 17%)` |
| `--destructive` | `hsl(0 100% 50%)` | `hsl(0 63% 31%)` |

### Colour roles

A component names the job a colour does, never a shade. The values are written once, in `libs/shared/ts/src/styles/colors.css`, and web and mobile both read them (the phone through `native-theme.cjs`, which splits each light and dark pair at build time, since its styling library reads `light-dark()` as black). The linters reject everything else, wherever it is written: a class, a constant, a prop, a style, an animation, a canvas or a stylesheet. That covers shades (`zinc-800`, `white`, `black/40`), values (`#fff`, `rgb()`), faded ink and faded surfaces, `dark:` or `light:` on a colour, a class name glued together from a variable, and a `z-index` above 40 without a name. `src/__tests__/design-lint.test.ts` plants one of each and fails if a linter lets it through; a new loophole is added there first.

| Class | Use it for |
|---|---|
| `bg-page`, `bg-sidebar` | The app page and its sidebars |
| `bg-panel` | A quiet container on the page: a settings section, a banner, an empty state |
| `bg-card` | A card that stands out from the page; in light the same sheet as a panel. Clickable: `hover:bg-card-hover` |
| `bg-inset` | A block inside a card |
| `bg-raised` | A card inside a panel |
| `bg-input` | A field you type into or pick from |
| `bg-control`, `hover:bg-control-hover` | A neutral button, a track, an avatar |
| `bg-tint` | A faint lift on any surface: a row or ghost button under the pointer |
| `bg-glass` | A floating bar or menu, with `backdrop-blur` |
| `bg-sunken` | A terminal or file preview |
| `text-ink-strong` | Titles |
| `text-ink` | Item titles and text that matters |
| `text-ink-body` | Paragraphs |
| `text-ink-muted` | Secondary text |
| `text-ink-faint` | Meta and timestamps |
| `text-ink-ghost` | Disabled and decorative |
| `border-line`, `border-line-strong` | Dividers, and the outline of a control |

A surface is never the shade of what it sits on. In light, grey sits on white and white sits on grey, however deep the boxes go: `apps/web/src/app/styles/surfaces.css` works it out, so pick the role by its job and never by the shade it should come out as. Do not paint a strip (a footer, a header) with its own parent's role; leave it unfilled.

`white` and `black` always mean white and black: text on a photo, on the accent or on a status fill. An icon on its own square is `IconTile`. If no role fits, add one to `colors.css` and to this table; do not reach for a shade.

### Status Colors

Always `/10` opacity background with matching text. Never solid color backgrounds for status.

| Status | Background | Text |
|---|---|---|
| Success | `bg-emerald-400/10` | `text-emerald-400` |
| Warning | `bg-amber-400/10` | `text-amber-400` |
| Error | `bg-red-400/10` | `text-red-400` |
| Info | `bg-blue-400/10` | `text-blue-400` |
| Pending | `bg-control` | `text-ink-muted` |
| Priority high | `bg-red-500/10` | `text-red-500` |
| Priority medium | `bg-yellow-500/10` | `text-yellow-500` |
| Priority low | `bg-blue-500/10` | `text-blue-500` |

### Selection

```css
::selection { background: #00364b; color: #0bf; }
```

## Typography

Three families do all the work. **Inter** for every UI surface, **PP Editorial New** for editorial moments only (landing hero, marketing display), and **Anonymous Pro** for code and technical content. Heading styles are set globally — use semantic HTML and styles apply automatically.

- **Display (PP Editorial New, 48px / 200):** Reserved for landing hero text. Never used inside the product.
- **Headline scale (Inter, 30 → 14px / 700):** `headline-lg` through `title-sm` map to `<h1>` through `<h6>`.
- **Body scale (Inter, 16 / 14 / 12px / 400):** Default product text.
- **Label (Inter, 12px / 500 / uppercase / wider tracking):** Section labels in settings panels and form groups.
- **Code (Anonymous Pro, 14px):** Inline code and code blocks. Inline code gets `border-radius: 10px` and `padding: 4px` globally.

### Font Families

| Token | Family | Use |
|---|---|---|
| `font-sans` | Inter | All UI — body, labels, buttons, inputs |
| `font-serif` | PP Editorial New (200, 400) | Editorial headings, landing hero text |
| `font-mono` | Anonymous Pro | Code blocks, `<code>`, technical content |

Never set `font-family` inline. Use the Tailwind class.

### Heading Scale

Set globally — use semantic HTML tags, styles apply automatically.

```
h1 → text-3xl font-bold
h2 → text-2xl font-bold
h3 → text-xl font-bold
h4 → text-lg font-bold
h5 → text-base font-bold
h6 → text-sm font-bold
```

### Text Patterns

**Uppercase section labels** (settings panels, card headers, form groups):

```tsx
<p className="text-xs font-medium uppercase tracking-wider text-ink-faint">Section Title</p>
```

**Truncation** — always truncate long strings in constrained containers:

```tsx
<span className="truncate">...</span>           // single line
<p className="line-clamp-2">...</p>             // two lines max
<p className="line-clamp-1 max-w-[200px]">...</p>
```

## Layout

The layout grid is a 4px-base spacing scale (`xs 4px` → `xxl 32px`). Most cards use `padding: lg (16px)` outer, `padding: md (12px)` inner. Vertical rhythm inside cards is `space-y-2` (8px). The product avoids fixed maximum widths in chat areas; settings and modals cap around 600px.

| Value | Use |
|---|---|
| `gap-1` / `gap-1.5` | Icon + label pairs |
| `gap-2` | Standard row items |
| `gap-3` | Section spacing inside cards |
| `space-y-2` | Vertical list of items inside a card |
| `p-3` | Inner card item padding |
| `p-4` | Outer card padding |
| `px-3` / `px-4` | Horizontal padding on inputs, buttons |

### Responsive Breakpoints

| Breakpoint | Value | Impact |
|---|---|---|
| Mobile | `max-width: 600px` | Full-width layouts, larger tap targets |
| Tablet | `max-width: 990px` | Navbar becomes full-width strip |
| `md:` | 768px | Text size shifts (`text-base` → `text-sm`) |

Core layout does not use `lg:`, `xl:`, or `2xl:` breakpoints.

### Dense Data Pages

Learnings from the settings → usage redesign. These apply to any screen that is
mostly numbers (usage, analytics, billing) — where the difference between
"Apple-quality" and "AI slop" is typography and restraint, not decoration.

**Typography & hierarchy**

- Hierarchy comes from **weight and tone, not size or case**. Card titles are
  `text-base font-semibold text-white`; supporting copy drops to
  `text-[13px] text-ink-faint`. Never uppercase-with-letter-spacing labels.
- Sentence case everywhere — "Usage this month", not "USAGE THIS MONTH".
- Numbers wear `tabular-nums`, and large counts use compact notation
  (`5.2k`, `300K`) — a stat is a glanceable word, not a paragraph of digits.
- One stat = value + one-line context (`62% · used today`). Never restate the
  same fact twice ("38% left" already implies "62% used" — pick one).
- Inline the metadata into the header row (`Activity 5.2k actions · 13-day
  streak`) instead of stacking caption lines under the title.

**Layout**

- One card = one `rounded-2xl bg-panel` surface, no borders, no nested
  card-in-card framing. Segregate sections with the page's `gap-4`, not
  dividers.
- Pair a wide chart with a fixed-width square bento (`flex items-stretch` +
  `min-w-0 flex-1` beside `w-44 shrink-0`) — the square card sets the row
  height and the flexible card's content stretches to fill it naturally
  (`flex-col` + `flex-1 min-h-0` on the filler). No hardcoded heights.
- Long lists collapse behind a progressive blur (`BlurStack`) with a floating
  chip — the fade must be the card's own background, never a black gradient.
- Explanations live in an `InformationCircleIcon` hover tooltip beside the
  title, never as visible caption text under a chart.

**Taste**

- One accent (`#00bbff`). Status hues (amber/red) appear only when something
  is genuinely approaching/at a limit — a healthy state never borrows them.
- If a label needs a legend to be understood, the label is wrong.
- Real rendered artwork (e.g. the badge medals in `public/badges/`) beats
  hand-built vector approximations; recolor variants with CSS filters instead
  of shipping near-duplicate assets.

## Elevation & Depth

Depth is conveyed through **tonal layering**, never shadows: `page`, `panel`, `card`, `control` in dark; in light, one sheet for every panel, card and menu, with white inside it. Nothing in the interface casts a shadow, floating things included; a menu, popover or tooltip is `panel`, which stands off the page by its fill. The linter rejects every shadow class. The one exception is a picture of a real thing (a letter, a stamp, a receipt, a phone, a map pin), which uses `shadow-object`.

An icon wears its role's full colour while the words beside it take the readable one. A coloured text role passes that colour down to every icon under it, so an icon never needs a colour of its own.

### Backdrop Blur Scale

| Level | Class | Use |
|---|---|---|
| Moderate | `backdrop-blur-lg` | Glass cards |
| Standard | `backdrop-blur-xl` | Panels overlaying content, floating cards |
| Maximum | `backdrop-blur-2xl` | Search overlays, full-screen modals |

## Shapes

The shape language is **soft and rounded**. Cards default to `rounded-2xl` (16px) for outer containers — large enough to read as a deliberate card, never `rounded-lg` (the Shadcn default which feels cramped). HeroUI controls take their radius from the gaia layer by size (8px sm, 12px md, 14px lg), never from a `rounded-*` class; the `shape` prop fixes it when a design calls for another (see "How to write frontend code"). Pills and avatars are fully rounded. Sharp corners (`rounded-none`) are not used anywhere in the product surface.

### Decision Table

| Context | Class |
|---|---|
| Dark cards — outer | `rounded-2xl` (16px) |
| Dark cards — inner items | `rounded-2xl` or `rounded-xl` (12px) |
| Images | `rounded-3xl` (24px) |
| HeroUI buttons and fields | no class: the size's radius; `shape` (`sm`, `md`, `lg`, `xl`, `pill`, `sharp`) to fix it |
| HeroUI chips | no class: a pill at weight 400, v2's chip default; `shape` (`sm`, `md`, `lg`) where v2 set `radius` |
| Badges, pills | `rounded-full` |
| Context menus | `rounded-xl` (12px) |

Never use `rounded-lg` on card containers — that's the Shadcn base radius, visually too small for cards.

## How to write frontend code

Frontend code is a HeroUI component plus layout classes plus a documented variant. Nothing else styles a HeroUI component.

### 1. Pick the component

Use the HeroUI v3 component from `@heroui/react`. Where a GAIA wrapper exists, it replaces the bare component everywhere (`checks.mjs heroui-usage` enforces it):

| Need | Use | Never |
|---|---|---|
| Button | `GaiaButton` (`components/shared/GaiaButton.tsx`) | HeroUI `Button`, Shadcn `ui/button`, `<button>` |
| Button that navigates | `LinkButton` (`components/shared/LinkButton.tsx`) | `<a>` styled as a button |
| Select trigger value | `GaiaSelectValue` | bare `Select.Value` (it renders the whole item) |
| List or select item | `GaiaListBoxItem` | bare `ListBox.Item` (it draws no selected check) |
| ComboBox input row | `ComboBoxInput` | a hand-built `ComboBox.InputGroup` |
| Switch, Checkbox | `<Switch><Switch.Control>…</Switch.Control></Switch>` | self-closing `<Switch />` (renders nothing) |

A wrapper exists only to change HeroUI's structure or behaviour (an extra part, a default render function, a clear button) or to add GAIA's variants to a component. Shadcn (`components/ui/`) is for what HeroUI lacks: sidebar, chart, calendar, input-otp.

### 2. Layout classes are free; the look comes from variants

On any HeroUI component or GAIA wrapper you may use layout utilities: `w-*`, `h-*`, `min-*`/`max-*`, `m-*`, `gap-*`, `flex`/`grid`/`order-*`, `self-*`, `justify-*`, `items-*`, font size and weight. You may not use a colour, background, border colour, `rounded-*` or padding class, inline or through a constant (`checks.mjs heroui-style-overrides` reads both). The look comes from these, all in `src/components/shared/`:

| Prop / option | Means | Values | Where |
|---|---|---|---|
| `variant` | the fill | Button: HeroUI's `primary`, `secondary`, `tertiary`, `ghost`, `danger`, `danger-soft`, `outline` plus GAIA's `default-solid`, `default-soft`, `accent-soft`, `success-soft`, `warning-soft`, `text`, `scrim` (a control laid over a picture), `quiet` (v2's light: no fill until hover), `property` (a side-panel value that opens an editor), `sunken` and `raised-ghost` (controls inside a zinc-800 editor), `row` (a list row's full-row press target). Field: `default`, `bare`, `transparent`, `underlined`, `translucent`, `subtle`, `inline` (text edited in place), `sunken` (a 36px zinc-900 editor control), `filled` (a zinc-800 block of writing). Tabs: `solid`, `light`, `underlined`, `sunken` (full-width zinc-900 track). Accordion: `light`, `shadow` | `GaiaButton variant=`, `inputVariants`, `tabsVariants`, `accordionVariants` |
| `color` | semantic colour where HeroUI has a `color` prop | `accent`, `success`, `warning`, `danger`, `default` | `Chip color=`, `tabsVariants`, `sliderVariants` |
| `size` | dimensions | `sm`, `md`, `lg`; Modal `xl`–`5xl` | the component's `size=`, `inputVariants`, `modalVariants` |
| `shape` | corners | `default` (the size's radius), `sharp` 2px, `sm` 8px, `md` 12px, `lg` 14px, `xl` 16px, `pill`; also on `Popover.Content` (`md`, `xl`) and `Dropdown.Popover` (`lg`) | `GaiaButton shape=`, `shapeVariants` |
| `tone` | text colour | `strong`, `ink`, `body`, `muted`, `faint`, `ghost` (the ink roles), `accent` | `GaiaButton tone=`, `toneVariants` |
| `hoverTone` | text colour on hover | `none`, `foreground`, `white`, `strong`, `bright`, `dim`, `muted`, `accent` | `GaiaButton hoverTone=`; `toneVariants({ interactive: true })` brightens to white |
| `placeholder` | field placeholder colour | the tone scale, `dim` to `ghost` | `inputVariants` |
| `tint` | strength of a soft fill | `default` (20%), `light` (15%) | `GaiaButton tint=`, `chipVariants` |
| `inset` | a button's or chip's horizontal padding | Button: `default`, `tight` (8px), `snug` (4px), `none`. Chip: `compact` (6px, 4px gap) | `GaiaButton inset=`, `chipVariants` |
| `surface` | the surface an element is, or sits on | overlays: `raised`, `secondary` (#1a1a1a), `bare` (no body, padding or shadow: the content is its own card), and v2's coloured tooltips `accent`, `foreground`, `danger`; dividers: `raised` (on a card) | `overlayVariants`, `separatorVariants`; Modal: `glass`, `inset`, `sunken`, `bare` in `modalVariants` |
| `fill`, `hoverFill` | the background of a part with no variant for it (a track, a tab list, a card) | `panel`, `card`, `raised`, `control`, `chip`, `tint`, `glass` | `fillVariants` |
| `side` | a thin line around a part, or under it as a rule | `all`, `bottom`, with `tone` `default` or `strong` | `hairlineVariants` |
| `density` | an accordion's vertical rhythm | `default`, `compact`, `flush` | `accordionVariants` |
| `labelPlacement` | where a field's label sits | `outside`, `inside` (v2's 56px field) | `fieldVariants` |
| `is*` | a boolean state | `isSelected`, `isBordered` | `chipVariants`, `avatarVariants` |
| `status` | a fact chip's DESIGN status pair (10% tint, 400 text) | `default`, `danger`, `success`, `warning`, `info` | `chipVariants` |
| `ring`, `fill` | the round to-do checkbox on `Checkbox.Control` | ring: `none`, `low`, `medium`, `high` (priority colours); fill: `default` (zinc-300), `muted` (zinc-500); size `sm`, `md` | `checkboxVariants` |
| slots | v2's small switch (40x24 track, 16px white thumb) and v2's month calendar on v3's parts | `control`, `thumb`; `base`, `header`, `heading`, `navButton`, `grid`, `headerCell`, `cell` | `switchVariants`, `calendarVariants` |

A variant function goes on `className`, with any layout classes passed through it:

```tsx
<GaiaButton variant="tertiary" size="sm" tone="muted" hoverTone="foreground">Cancel</GaiaButton>
<Chip className={toneVariants({ tone: "dim", className: "shrink-0" })}>Draft</Chip>
<Input className={inputVariants({ variant: "translucent", placeholder: "faint" })} />
```

Tabs and accordions style several parts, so their functions return one class function per part (slot names as in HeroUI):

```tsx
const tabs = tabsVariants({ variant: "light", size: "sm" });
<Tabs className={tabs.base()}>
  <Tabs.List className={tabs.tabList({ className: "w-full" })}>
    <Tabs.Tab id="a" className={tabs.tab()}>A<Tabs.Indicator className={tabs.tabIndicator()} /></Tabs.Tab>
  </Tabs.List>
  <Tabs.Panel id="a" className={tabs.tabPanel()}>…</Tabs.Panel>
</Tabs>
```

### 3. Colours, type and radii

Neutrals are the colour roles; the brand and status colours are `accent`, `success`, `warning` and `danger` (`text-accent`, `bg-success-soft`). Type is Tailwind's scale (`text-xs` to `text-4xl`). There are no v2 names: no `primary`, `default-500`, `foreground-500`, `content1`, `text-small` or `rounded-medium`. Plain elements (a card `div`, a layout wrapper) style with utilities directly, following the dark card contract below.

### 4. A new page or section

1. Put the route in its group and import exactly one area stylesheet at the top of the page, or inherit one from its layout: `styles/marketing.css` (landing pages), `styles/content.css` (SEO and content pages: the programmatic families and guides), `styles/directory.css` (the marketplace and blog, whose search, filter and share menus the content pages never render) or `styles/app.css` (the signed-in app). `pnpm area-css` fails when a page has none or two.
2. Build it from sections 1 and 2. A settings page is `Card`s holding `TextField` or `Select` (`fieldVariants`, `inputVariants({ variant: "translucent" })`), `Switch`, `GaiaButton` and `Separator`. A marketing section is layout `div`s plus `LinkButton`, `Chip` and plain text.
3. Run `pnpm area-css` (`pnpm dev` runs it too) and commit `styles/generated/*.css`; `pnpm build` only checks them and fails when one is stale. It derives each area's Tailwind sources and HeroUI component sheets from the routes' imports; a stale file fails the web tests.

### 5. When the look you need does not exist

Add it once: a value on the owning variant function in `src/components/shared/`, its rule on HeroUI's BEM class in `styles/gaia.css` when a utility cannot reach the part, any new value as a token in `styles/tokens.css`, and a row in the table above. Never a className at the call site, a constant holding classes, or a new wrapper. The overrides that predate the rule are listed, each with its reason, in `scripts/ci/baselines/heroui-style-overrides.txt`, which only shrinks.

### 6. Checks and review

- Lint (`lint-node`): `checks.mjs heroui-style-overrides` and `checks.mjs heroui-usage` (v3 APIs only, controls with their parts, wrappers over bare components).
- Web tests: `css-token-completeness` (every `var(--x)` the shipped sheets read is defined) and `tailwind-source-globs` (the area sheets are fresh and every source exists).
- Every rendered screen, light and dark (`mise web:screens`, and `web-screens` in the merge queue): no box the shade of what it sits on, no grey outside the approved few, no shadow, no faded icon, no text that is hard to read.
- Before merging a UI change, run `mise web:visual:review <base>` on the M4 and read the `review.html` it writes.

## Components

GAIA composes from **HeroUI v3** (`@heroui/react`) for every control and overlay, the GAIA wrappers and variant functions in `src/components/shared/` that give it GAIA's look, and GAIA-native cards built directly to the dark card contract. **Shadcn** (`src/components/ui/`) remains for what HeroUI lacks (sidebar, chart, calendar, input-otp, context menu); its copies of HeroUI primitives are legacy, not for new code. Start with "How to write frontend code" above.

### Chat Bubbles

`.imessage-bubble` (`apps/web/src/app/styles/base.css`) is shared by bot (`imessage-from-them`, `card`) and user (`imessage-from-me`, primary) bubbles. Never override its padding per call site.

| Property | Value | Why |
|---|---|---|
| Radius | `20px` (`--bubble-radius`) | A one-line bubble is a capsule exactly `2 × radius` tall |
| Line height | `24px` (`--bubble-line-height`) at 16px Inter | Inter centres the cap height in a 24px line, so text sits optically centred |
| Block padding | `radius − line-height / 2` = `8px` | One line = 40px; each further line adds 24px |
| Inline padding | `16px` (`lg`) | Matches the ~14px from cap top to the bubble edge |

The last block inside a bubble carries no bottom margin (`p` and `li` use `last:mb-0`), and a reply that is only a list marker ("42.") renders as text, not as an empty list.

### Dark Card Styling Contract

Most data cards, tool sections, and info panels follow this two-tone pattern (no borders anywhere). It's the default, not a mandate — a card with a deliberately distinct presentation (e.g. an OS-style notification banner) may diverge when the design calls for it.

| Layer | Classes |
|---|---|
| Outer container | `rounded-2xl bg-card p-4 w-fit min-w-[400px]` |
| Outer (accordion variant) | `rounded-2xl bg-card p-3 py-0` |
| Inner item | `rounded-2xl bg-inset p-3` |
| Inner item (compact) | `rounded-xl bg-inset p-3` |
| Section header | `text-sm font-semibold text-ink-strong mb-3` |
| Item title | `text-sm font-medium text-ink` |
| Item title (prominent) | `text-sm font-medium text-ink-strong` |
| Body text | `text-xs text-ink-muted` |
| Meta / timestamp | `text-xs text-ink-faint` |
| Item spacing | `space-y-2` |
| Status badge | `rounded-full px-2 py-0.5 text-xs` + status color |
| Section divider | `<Separator className={separatorVariants({ surface: "raised" })} />` (HeroUI) |
| Glass variant | `rounded-2xl bg-glass p-4 backdrop-blur-xl` |
| Hoverable list item | `p-4 transition-all hover:bg-tint` (no bg, just overlay on hover) |

### Card Template

```tsx
"use client";

const statusClasses = {
  success: "bg-emerald-400/10 text-emerald-400",
  error: "bg-red-400/10 text-red-400",
  warning: "bg-amber-400/10 text-amber-400",
  info: "bg-blue-400/10 text-blue-400",
  pending: "bg-control text-ink-muted",
} as const;

export default function MyCard({ title, items, badge }) {
  return (
    <div className="rounded-2xl bg-card p-4 w-fit min-w-[400px]">
      <div className="flex items-center justify-between mb-3">
        <p className="text-sm font-semibold text-ink-strong">{title}</p>
        {badge && (
          <span className="rounded-full bg-control px-2 py-0.5 text-xs text-ink-muted">
            {badge}
          </span>
        )}
      </div>
      <div className="space-y-2">
        {items.map((item) => (
          <div key={item.id} className="rounded-2xl bg-inset p-3">
            <div className="flex items-center justify-between gap-2">
              <span className="text-sm font-medium text-ink">{item.label}</span>
              <span className={`rounded-full px-2 py-0.5 text-xs ${statusClasses[item.status]}`}>
                {item.value}
              </span>
            </div>
            {item.meta && <p className="text-xs text-ink-faint mt-1">{item.meta}</p>}
          </div>
        ))}
      </div>
    </div>
  );
}
```

### Shadcn (`src/components/ui/`)

Style: `new-york`, base: `zinc`, CSS variables on.

| Component | Key details |
|---|---|
| `Button` | Variants: `default`, `destructive`, `outline`, `secondary`, `ghost`, `link` · Sizes: `default`, `sm`, `lg`, `icon` |
| `Input` | `h-9 rounded-md shadow-xs` · focus ring · `aria-invalid` error state |
| `Textarea` | Same as Input · `min-h-16` · auto-height via `field-sizing-content` |
| `Dialog` | Zoom + fade entrance/exit — use for confirmations, forms requiring focus |
| `Sheet` | Fade-in slide panel — use for side panels, settings drawers |
| `Popover` | Anchored overlay — use for inline pickers, contextual options |
| `Tooltip` | Hover label only — no interactive content |
| `DropdownMenu` / `ContextMenu` | Action lists |
| `Accordion` | Animated expand/collapse |
| `Avatar` | `rounded-full`, image + fallback |
| `Skeleton` | `animate-pulse rounded-md` |
| `ScrollArea` | Radix scrollable with edge shadows |
| `Sidebar` | Collapsible, `Cmd/Ctrl+B` toggle, cookie-persisted |

### HeroUI v3 (`@heroui/react`)

Every control and overlay. "How to write frontend code" above lists the wrappers and every variant; this section lists the dimensions the gaia layer gives them.

| Component | Standard usage |
|---|---|
| `GaiaButton` | Every button. `default-solid` (`control`) is the neutral filled button for secondary actions on dark cards, where HeroUI's `tertiary` (`card`) disappears into the card; `default-soft` is v2's flat button (a see-through grey); `success-soft` / `warning-soft` / HeroUI's `danger-soft` are status text on its tint; `accent-soft` is a highlighted non-primary action; `text` is the small inline text action |
| `Chip` | Status badges · `variant="soft"` with `color`, text in `<Chip.Label>` |
| `Accordion` | Expandable card sections · `accordionVariants` |
| `Tabs` | Tabbed card content · `tabsVariants` |
| `ProgressBar`, `Avatar`, `ScrollShadow` | Progress, contact avatars, overflowing lists |

Chart palette (Recharts), cyan-led like the rest of the UI: `["#00bbff", "#34d399", "#60a5fa", "#f472b6", "#fb923c"]`; pie and radial charts use `["#00bbff", "#34d399", "#60a5fa", "#a78bfa", "#f472b6"]`. Both are `CHART_PALETTE` / `PIE_PALETTE` in `apps/web/src/config/openui/theme.ts`; import them rather than restating the colours.

### HeroUI control dimensions

v2's sizes on v3's components: each value is a `--gaia-*` token in `apps/web/src/app/styles/tokens.css`, applied once in the `gaia` layer (`styles/gaia.css`). Never restate them per component.

| Control | sm | md (default) | lg |
|---|---|---|---|
| Button height | 32px | 40px | 48px |
| Button min-width | 64px | 80px | 96px |
| Button text | 12px | 14px | 16px |
| Button radius | 8px | 12px | 14px |
| Icon-only button | 32px square, 8px radius | 40px square | 48px square |
| Chip min-height | 24px | 28px | 32px |
| Chip text | 12px | 14px | 16px |
| Chip radius | full | full | full |
| Field height | 32px (`inputVariants({ size: "sm" })`) | 40px; 56px with the label inside | |
| Checkbox control | 20px, 8px gap to its label | | |

Buttons use font-weight 400. Field text is 14px at every width and field placeholders v2's foreground-500 (`--field-placeholder`). List and menu items are 34px rows on an 8px radius. Overlays keep v2's radii: popover, select, dropdown and modal 14px, tooltip 12px. Dividers are the translucent `--separator` (white at 15%). Tables have 8px by 12px cells, no row rules, and the selected row on `--default-soft`. A danger menu item is red whether or not its text sits in a Label. Modals wider than 32rem take `modalVariants({ size })` on `Modal.Dialog` and no size on the Container.

### Overlay Hierarchy

| Use case | Component |
|---|---|
| Destructive confirmation, focused form | HeroUI `Modal` (or `AlertDialog`) |
| Side panel, settings, multi-step flow | HeroUI `Drawer` |
| Inline picker, date selector, contextual detail | HeroUI `Popover` |
| Single-line label on hover | HeroUI `Tooltip` |
| Action list from a trigger | HeroUI `Dropdown` + `Menu` |
| Right-click actions | Shadcn `ContextMenu` (HeroUI has none) |

### Forms & Validation

```tsx
<FormField
  control={form.control}
  name="fieldName"
  render={({ field }) => (
    <FormItem>
      <FormLabel>Label</FormLabel>
      <FormControl>
        <Input placeholder="..." {...field} />
      </FormControl>
      <FormMessage />  {/* auto-shows error */}
    </FormItem>
  )}
/>
```

| State | Visual |
|---|---|
| Default | `border-input bg-transparent` |
| Focus | `ring-ring/50 ring-[3px] border-ring` |
| Error | `ring-destructive/20 border-destructive` (via `aria-invalid`) |
| Disabled | `opacity-50 cursor-not-allowed` |
| Loading | `cursor-wait` (set `disabled` on the input) |

Error state is driven by `aria-invalid={!!error}` — styling is applied automatically by the Input component.

### Interactive States

| State | Classes |
|---|---|
| Hover (standard) | `hover:bg-accent` · `hover:bg-primary/90` · `hover:opacity-80` |
| Hover (dark surface) | `hover:bg-tint` — a faint lift on any surface |
| Focus visible | `focus-visible:ring-ring/50 focus-visible:ring-[3px] focus-visible:border-ring` |
| Active / press | `active:scale-95` |
| Disabled | `disabled:opacity-50 disabled:pointer-events-none disabled:cursor-not-allowed` |
| Error | `aria-invalid:ring-destructive/20 aria-invalid:border-destructive` |
| Hover reveal | `opacity-0 transition-all group-hover:opacity-100` (parent needs `group`) |

### Loading & Empty States

| Pattern | When |
|---|---|
| `<Skeleton className="h-4 w-32 rounded-md" />` | Known content shape, replacing text/images |
| `animate-pulse` on the container | Unknown shape, shimmer a region |
| `animate-spin` on an icon | Inline action in progress |
| Full `<LoadingIndicator />` | Whole chat response pending |

Empty state pattern (no shared component — build inline):

```tsx
<div className="flex flex-col items-center gap-2 py-8 text-center">
  <SomeIcon className="text-ink-ghost" size={24} />
  <p className="text-sm text-ink-muted">No items yet</p>
  <p className="text-xs text-ink-faint">Optional sub-text</p>
</div>
```

## Do's and Don'ts

- Do use the `accent` (`#00bbff`) for the single most important action per screen — never on multiple buttons in the same view.
- Do layer cards as `bg-card` outer over `bg-inset` inner — this two-tone is the entire separation mechanism.
- Do render status with `<color>/10` background + full `<color>` text. Never solid status backgrounds.
- Do use icons from `@icons` (`@theexperiencecompany/gaia-icons`). Never raw SVG.
- Do use `cn()` from `@/lib/utils` for conditional class merging, and `tv()` for components with multiple visual variants.
- Do use Sileo for toasts — it is mounted globally; just call the toast function.
- Do truncate long strings in constrained containers with `truncate` or `line-clamp-N`.
- Don't put `border-`, `ring-`, or `outline-` anywhere in the card tree. Depth comes from tonal layering only.
- Don't use `rounded-lg` on card containers. It is the Shadcn default and visually too cramped — use `rounded-2xl` (16px).
- Don't use Unicode symbols (`→`, `↗`, `•`, `✓`, `×`) as UI elements. Always use icon components from `@icons`.
- Don't use solid color backgrounds for status states. Always pair `/10` background with full color text.
- Don't import from `framer-motion` — import from `motion/react`. `AnimatePresence` is required for exit animations.
- Don't add another `<Toaster>` or import from `sonner` / `react-hot-toast`. Sileo is the only toast library.
- Don't set `font-family` inline. Use the Tailwind class (`font-sans` / `font-serif` / `font-mono`).
- Don't mix `rounded-md` and `rounded-xl` corners on adjacent siblings — pick one rhythm per surface.

## Icons

All icons come from `@icons` (`@theexperiencecompany/gaia-icons`). Never raw SVGs.

```typescript
import { CheckmarkCircle02Icon, Alert01Icon, Copy01Icon } from "@icons";
```

Icons accept `className`, `height`, `width`, and `size` props.

| Context | Value |
|---|---|
| Inline (badges, text) | `height={17}` |
| Action buttons | `size={16}` |
| Prominent / decorative | `size={24}` |

```tsx
<Button variant="ghost" size="icon">
  <Copy01Icon className="h-4 w-4" />
</Button>

<Alert01Icon className="text-warning-500" height={17} />

<SomeIcon className="transition-all duration-200 group-hover:scale-110" />
```

Icons are named `{Name}Icon` — e.g. `Brain02Icon`, `CheckmarkCircle01Icon`.

## Animations

| Class | Duration | Use |
|---|---|---|
| `animate-spin` | Infinite | Loading spinner |
| `animate-pulse` | Infinite | Skeleton placeholder |
| `animate-accordion-down` | 0.2s ease-out | Accordion open |
| `animate-accordion-up` | 0.2s ease-out | Accordion close |
| `animate-scale-in` | 0.4s bounce | Element entrance |
| `animate-scale-in-blur` | 0.5s bounce | Blurred entrance |
| `animate-shimmer` | 2s linear | Shimmer effect |
| `animate-shake` | 0.7s | Error shake |

Default transition: `transition-all duration-200`. Use this everywhere unless a specific property needs targeting.

| Scenario | Classes |
|---|---|
| All properties | `transition-all duration-200` |
| Color only | `transition-colors duration-200` |
| Button press | `active:scale-95 transition-all! duration-300` |

| Easing | Value | Use |
|---|---|---|
| Default | `ease` | Most transitions |
| Exit / entrance | `ease-out` | Entrances, exits |
| Bounce | `cubic-bezier(0.34, 1.56, 0.64, 1)` | `scale-in`, `scale-in-blur` |

### Letters

A letter (the founder letter, a brief's sheet, the unfolding edition, the folded letter in chat) moves on its own curves, all in `apps/web/src/components/shared/letterMotion.ts`. Import them; never restate a curve.

| Token | Duration | Easing | Use |
|---|---|---|---|
| `LETTER_OPEN_TRANSITION` | 0.4s | `[0.33, 1, 0.68, 1]` | A letter and its backdrop arriving |
| `LETTER_CLOSE_TRANSITION` | 0.2s | `[0.4, 0, 1, 1]` | Leaving: fades and shrinks to `LETTER_EXIT_SCALE` (0.96) |
| `LETTER_REDUCED_TRANSITION` | 0.15s | `easeOut` | Reduced motion: a plain fade both ways |
| `LETTER_TRAVEL_TRANSITION` | 0.5s | `[0.32, 0.72, 0, 1]` | A chat letter travelling from where it lay |
| `LETTER_CREASE_TRANSITION` | 0.42s | `[0.5, 0, 0.15, 1]` | Each crease of an unfolding edition |
| `LETTER_HOVER_EASE` | 300ms | `cubic-bezier(0.23, 1, 0.32, 1)` | The folded chat letter lifting under the pointer |

### Framer Motion

Import from `motion/react` — not `framer-motion`.

```typescript
import { AnimatePresence, m } from "motion/react";

<AnimatePresence mode="wait">
  {visible && (
    <m.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
      {content}
    </m.div>
  )}
</AnimatePresence>
```

`AnimatePresence` is required for exit animations. Keep durations ≤ 300ms for micro-interactions, ≤ 500ms for entrances.

## Toasts & Notifications

Library: **Sileo**. Already mounted globally — just call the toast function. Never add another `<Toaster>` or import from `sonner` / `react-hot-toast`.

Toast style: dark fill (`#262626`), white title, white/75 description, top-right position. A title shows exactly as written: Sileo's own `text-transform: capitalize` is removed in `patches/sileo@0.1.4.patch`, so write titles in sentence case.

Action button colors are applied automatically by type: error → red, warning → amber, success → green, info → blue.

## Styling Tools

### `cn()`

Use `cn()` from `@/lib/utils` for all conditional class merging. Never string concatenation.

```typescript
import { cn } from "@/lib/utils";

<div className={cn("base-class", condition && "conditional-class", className)} />
```

### `tv()` (tailwind-variants)

A component with visual variants defines them with `tv()` from `tailwind-variants`, the library HeroUI's own variants use. A HeroUI component's variants live in `src/components/shared/` (see "How to write frontend code"). Never `cva`.

```typescript
import { tv } from "tailwind-variants";

const cardVariants = tv({
  base: "rounded-2xl p-4",
  variants: { depth: { outer: "bg-card", inner: "bg-inset" } },
});
```

## Dark / Light Mode

Every screen works in both themes, and a component never asks which one it is in. Each colour role holds its light and its dark value on one line, `--color-card: light-dark(#f7f6f4, #27272a)`, in `libs/shared/ts/src/styles/colors.css`, for web and mobile alike. A visitor gets the theme their device is set to, on every page; Settings, Preferences overrides it for that device.

- **Words and icons**: words read `--text-color-*`, which light darkens; the icon beside them keeps the full colour (`apps/web/src/app/styles/roles.css`).
- **The same in both themes**: `on-bright` and `on-dark` for words on a fill that never changes, `sheet` for a document or QR code, `paper` for print, `void` for the black behind a photo, `scrim` and `gleam` (faded, `bg-scrim/40`) to darken or light a picture.
- **A logo, a copy of another app, a picture or a colour the user picks** keeps raw values, in a file `biome.json` lists under `no-color-value`.
- **On a photo or solid black**: put `on-media` on the area. Everything inside keeps its dark colours.
- **A colour somebody picked** (calendar, project): `style={{ "--picked": color }}` with `bg-picked`, `bg-picked-soft`, `text-picked`.
- **A canvas** cannot read a variable: `roleColor("card")` from `@/lib/theme/roleColor`.

- **Layout surfaces** → `bg-background text-foreground` (auto-switches via CSS vars)
- **Cards** → `bg-card` / `bg-inset`, no `dark:` needed
- **`dark:` and `light:`** only for a different picture or layout, never for a colour
- Brand cyan (`#00bbff`) is the same in both modes

## Scrollbars

Global scrollbar is already styled (8px, pill-shaped, `line-strong` thumb). Use `.no-scrollbar` to suppress chrome on scroll areas where it would be distracting.

## New Card Checklist

- [ ] Outer: `rounded-2xl bg-card p-4`
- [ ] Inner items: `rounded-2xl bg-inset p-3`
- [ ] No `border-`, `ring-`, `outline-` anywhere
- [ ] Icons from `@icons` only
- [ ] Status colors use `/10` opacity backgrounds
- [ ] Width: `w-fit min-w-[400px]` or `w-full`
- [ ] If it's a native tool card: one shared card in `libs/shared/ts/src/cards`, registered in `CARD_RENDERERS`
