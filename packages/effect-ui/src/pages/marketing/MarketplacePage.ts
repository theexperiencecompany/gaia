import { Component, Query, UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import {
  CHEVRON_DOWN_PATH,
  CHEVRON_LEFT_PATH,
  ELLIPSIS_DOTS,
  FORWARD_PATHS,
  integrationLogoPath,
  isRenderableIconSrc,
  MARKETPLACE_GLYPHS,
} from "./marketplaceIcons";

/**
 * `/marketplace`, ported 1:1 from
 * `apps/web/src/app/[locale]/(landing)/marketplace/page.tsx`,
 * `marketplace/client.tsx`, `IntegrationsFilters.tsx`,
 * `PublicIntegrationCard.tsx`, `MarketplaceDirectory.tsx` and
 * `components/seo/HubPageNav.tsx`.
 *
 * The React route renders three static blocks server-side and one client
 * block: the header, the A-to-Z directory and the pagination around it come
 * from `getNativeIntegrations()` + `getAllCommunityIntegrations()`, while the
 * searchable card grid mounts under `<Suspense>` and fetches
 * `GET /api/v1/integrations/community` in the browser. The Effect page takes
 * the server blocks as props and asks the same endpoint through a
 * `Query.Service` when the filters change, so the two branches read one
 * catalogue and one listing endpoint.
 *
 * Classes are the ones `@heroui/theme` resolves for the same props:
 * `chip({ variant, color, size: "lg" })` plus the call site's classes,
 * `select({ variant: "flat", color: "default", size: "md" })` with `w-40`,
 * `input({ variant: "flat", color: "default", size: "md" })` with the call
 * site's width classes, `skeleton({})` and
 * `pagination({ variant: "faded", color: "primary", size: "md" })` with
 * `cursor-pointer!`. The substitutions are the ones HeroUI drives from
 * JavaScript: the sort `Select`'s popover is a native `<select>` laid over the
 * trigger (as on /contact), the data attributes are the exact ones a resting
 * render carries, and the Pagination cursor (an absolutely positioned,
 * `opacity-0` element until a page is pressed) is not rendered.
 *
 * Not ported, all listed in the route report:
 *
 * - Search debounce is `debounce: "300 millis"`, but category, sort and page
 *   presses wait it out too; React only debounces the search field.
 * - Page changes do not smooth-scroll to 400px as React does.
 * - `next/image` is a plain `<img>` at the same `src` and box, so raster logos
 *   lose the optimizer's srcset; `next/link` is the `<a href>` it renders.
 * - `?refresh=true`'s cache bust and the console warnings are React-only.
 * - HeroUI's hover tooltip on the platform byline is hover surface; the
 *   resting byline is what both branches paint.
 * - Relative dates use a vendored copy of date-fns' English
 *   `formatDistanceToNow` (see `distanceToNow` below).
 */

// ---------------------------------------------------------------------------
// Props and API shapes
// ---------------------------------------------------------------------------

const ITEMS_PER_PAGE = 18;
const ALL_CATEGORIES = "all";

const IntegrationTool = Schema.Struct({
  name: Schema.String,
  description: Schema.optional(Schema.NullOr(Schema.String)),
  destructive: Schema.optional(Schema.Boolean),
});

const IntegrationCreator = Schema.Struct({
  name: Schema.optional(Schema.NullOr(Schema.String)),
  picture: Schema.optional(Schema.NullOr(Schema.String)),
});

/** `CommunityIntegrationItem` from `@shared/api/generated`, plus the card's `source`. */
const CommunityIntegration = Schema.Struct({
  integrationId: Schema.String,
  slug: Schema.String,
  name: Schema.String,
  description: Schema.String,
  category: Schema.String,
  iconUrl: Schema.NullOr(Schema.String),
  cloneCount: Schema.Number,
  toolCount: Schema.Number,
  tools: Schema.Array(IntegrationTool),
  publishedAt: Schema.NullOr(Schema.String),
  creator: Schema.NullOr(IntegrationCreator),
  source: Schema.optional(Schema.Literals(["platform", "custom"])),
});

export type CommunityIntegration = typeof CommunityIntegration.Type;

const CommunityListResponse = Schema.Struct({
  integrations: Schema.Array(CommunityIntegration),
  total: Schema.Number,
  has_more: Schema.Boolean,
});

/** One `HubPage<CommunityIntegration>` as the directory renders it. */
const DirectoryItem = Schema.Struct({
  slug: Schema.String,
  name: Schema.String,
});

const DirectorySection = Schema.Struct({
  id: Schema.String,
  label: Schema.String,
  items: Schema.Array(DirectoryItem),
});

export const DirectorySectionSchema = DirectorySection;

const DirectoryPage = Schema.Struct({
  page: Schema.Number,
  sections: Schema.Array(DirectorySection),
});

export type DirectoryPage = typeof DirectoryPage.Type;

/** `INTEGRATION_CATEGORIES` from features/integrations/constants/categories.ts. */
export const MARKETPLACE_CATEGORIES: readonly { key: string; label: string }[] =
  [
    { key: "all", label: "All" },
    { key: "productivity", label: "Productivity" },
    { key: "communication", label: "Communication" },
    { key: "developer", label: "Developer" },
    { key: "analytics", label: "Analytics" },
    { key: "finance", label: "Finance" },
    { key: "ai-ml", label: "AI & ML" },
    { key: "education", label: "Education" },
    { key: "personal", label: "Personal" },
    { key: "capabilities", label: "Capabilities" },
    { key: "other", label: "Other" },
  ];

const SORT_OPTIONS = [
  { key: "popular", label: "Most Popular" },
  { key: "recent", label: "Most Recent" },
  { key: "name", label: "Name (A-Z)" },
] as const;

const MarketplaceProps = Schema.Struct({
  /** `getNativeIntegrations()`: already platform-only, priority-sorted. */
  native: Schema.Array(CommunityIntegration),
  /** `directoryPages[0]`, or null when the catalogue is empty. */
  directory: Schema.NullOr(DirectoryPage),
  directoryTotalPages: Schema.Number,
  /** `?search=` / `?category=`, which React reads with useSearchParams. */
  initialSearch: Schema.String,
  initialCategory: Schema.String,
});

export type MarketplaceProps = typeof MarketplaceProps.Type;

const MarketplaceModel = Schema.Struct({
  search: Schema.String,
  category: Schema.String,
  sort: Schema.Literals(["popular", "recent", "name"]),
  page: Schema.Number,
  /** Cards whose `iconUrl` failed to load; React keeps the same per-card flag. */
  brokenIcons: Schema.Array(Schema.String),
});

export type MarketplaceModel = typeof MarketplaceModel.Type;

export const MarketplaceMessage = UiSchema.TaggedEnum({
  UpdatedSearchQuery: { query: Schema.String },
  PressedCategory: { category: Schema.String },
  SelectedSort: { sort: Schema.Literals(["popular", "recent", "name"]) },
  PressedPage: { page: Schema.Number },
  FailedIcon: { id: Schema.String },
});

type MarketplaceH = H<typeof MarketplaceMessage.Type>;

// ---------------------------------------------------------------------------
// HeroUI classes
// ---------------------------------------------------------------------------

const HEADER = "mb-12";
const HEADER_TITLE =
  "mb-4 font-serif text-5xl font-normal text-foreground md:text-7xl";
const HEADER_COPY = "max-w-2xl text-lg font-light text-foreground-500";

const FILTERS = "mb-8 space-y-4";
const FILTERS_ROW = "flex flex-col gap-3 sm:flex-row sm:items-start sm:gap-5";
const CHIPS = "flex flex-1 min-w-0 flex-wrap items-center gap-2";
const CONTROLS = "flex shrink-0 items-center gap-3";

// `chip({ variant: "solid", color: "primary", size: "lg" })` plus the call
// site's "cursor-pointer font-light! backdrop-blur-2xl!".
const CHIP_SOLID =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full bg-primary text-primary-foreground cursor-pointer font-light! backdrop-blur-2xl!";
// `chip({ variant: "flat", color: "default", size: "lg" })` plus the call
// site's classes; the merge keeps both the theme's bg-default/40 and the
// call site's bg-white/5!.
const CHIP_FLAT =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full bg-default/40 cursor-pointer font-light! backdrop-blur-2xl! bg-white/5! text-foreground-500";
const CHIP_CONTENT = "flex-1 text-inherit font-normal px-2";

// `select({ variant: "flat", color: "default", size: "md" })` with `w-40`.
const SELECT_BASE =
  "group inline-flex flex-col relative w-40 transition-background motion-reduce:transition-none !duration-150";
const SELECT_MAIN_WRAPPER = "w-full flex flex-col";
const SELECT_TRIGGER =
  "relative px-3 gap-3 w-full inline-flex flex-row items-center shadow-xs tap-highlight-transparent group-data-[focus=true]:bg-default-200 h-10 min-h-10 rounded-medium bg-default-100 data-[hover=true]:bg-default-200 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2";
const SELECT_INNER_WRAPPER =
  "inline-flex h-fit w-[calc(100%_-theme(spacing.6))] min-h-4 items-center gap-1.5 box-border";
const SELECT_VALUE =
  "text-foreground-500 font-normal w-full text-start text-small truncate group-data-[has-value=true]:text-default-foreground";
const SELECT_ICON =
  "absolute end-3 w-4 h-4 transition-transform duration-150 ease motion-reduce:transition-none data-[open=true]:rotate-180";
const NATIVE_SELECT =
  "absolute inset-0 z-10 h-full w-full cursor-pointer appearance-none border-0 bg-transparent p-0 opacity-0 outline-none";

// `input({ variant: "flat", color: "default", size: "md" })` merged with the
// call site's "flex-1 sm:w-72 sm:flex-none min-w-0".
const INPUT_BASE =
  "group flex flex-col data-[hidden=true]:hidden w-full relative justify-end data-[has-label=true]:mt-[calc(var(--heroui-font-size-small)_+_10px)] flex-1 sm:w-72 sm:flex-none min-w-0";
const INPUT_MAIN_WRAPPER = "h-full flex flex-col";
const INPUT_WRAPPER =
  "relative w-full inline-flex tap-highlight-transparent flex-row items-center shadow-xs px-3 gap-3 bg-default-100 data-[hover=true]:bg-default-200 group-data-[focus=true]:bg-default-100 h-10 min-h-10 rounded-medium transition-background motion-reduce:transition-none !duration-150 outline-solid outline-transparent group-data-[focus-visible=true]:z-10 group-data-[focus-visible=true]:ring-2 group-data-[focus-visible=true]:ring-focus group-data-[focus-visible=true]:ring-offset-2 group-data-[focus-visible=true]:ring-offset-background";
const INPUT_INNER_WRAPPER = "inline-flex w-full items-center h-full box-border";
const INPUT_FIELD =
  "w-full font-normal bg-transparent !outline-solid placeholder:text-foreground-500 focus-visible:outline-solid outline-transparent data-[has-start-content=true]:ps-1.5 data-[has-end-content=true]:pe-1.5 data-[type=color]:rounded-none file:cursor-pointer file:bg-transparent file:border-0 autofill:bg-transparent bg-clip-text dark:autofill:[-webkit-text-fill-color:hsl(var(--heroui-foreground))] [&::-ms-reveal]:hidden text-small group-data-[has-value=true]:text-default-foreground";

const COUNT = "mb-6 text-sm text-zinc-500";
const GRID = "grid grid-cols-1 gap-6 md:grid-cols-2 lg:grid-cols-3";
const EMPTY = "py-20 text-center";
const EMPTY_TITLE = "text-zinc-400";
const EMPTY_HINT = "mt-2 text-sm text-zinc-500";
const PAGINATION_CONTAINER = "mt-12 flex justify-center";

const PAGINATION_BASE =
  "p-2.5 -m-2.5 overflow-x-scroll scrollbar-hide cursor-pointer!";
const PAGINATION_WRAPPER =
  "flex flex-nowrap h-fit max-w-fit relative gap-1 items-center overflow-visible rounded-medium";
const PAGINATION_ITEM =
  "tap-highlight-transparent select-none touch-none border-medium border-default data-[pressed=true]:scale-[0.97] transition-transform-background flex flex-wrap truncate box-border items-center justify-center text-default-foreground outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 data-[disabled=true]:text-default-300 data-[disabled=true]:pointer-events-none shadow-xs bg-default-50 [&[data-hover=true]:not([data-active=true])]:bg-default-100 active:bg-default-200 min-w-9 w-auto h-9 text-small px-2 rounded-medium";
const PAGINATION_ARROW =
  "flex flex-wrap truncate box-border items-center justify-center text-default-foreground outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 data-[disabled=true]:text-default-300 data-[disabled=true]:pointer-events-none shadow-xs bg-default-50 [&[data-hover=true]:not([data-active=true])]:bg-default-100 active:bg-default-200 min-w-9 w-auto h-9 text-small px-2 rounded-medium";
const PAGINATION_ELLIPSIS =
  "group-hover:hidden group-data-[focus-visible=true]:hidden";
const PAGINATION_FORWARD =
  "hidden group-hover:block group-data-[focus-visible=true]:block data-[before=true]:rotate-180";

// `skeleton({})` base and content, as in the integrations port.
const SKELETON_BASE =
  "group relative overflow-hidden bg-content3 dark:bg-content2 pointer-events-none before:opacity-100 before:absolute before:inset-0 before:-translate-x-full before:border-t before:border-content4/30 before:bg-gradient-to-r before:from-transparent before:via-content4 dark:before:via-default-700/10 before:to-transparent after:opacity-100 after:absolute after:inset-0 after:-z-10 after:bg-content3 dark:after:bg-content2 data-[loaded=true]:pointer-events-auto data-[loaded=true]:overflow-visible data-[loaded=true]:!bg-transparent data-[loaded=true]:before:opacity-0 data-[loaded=true]:before:-z-10 data-[loaded=true]:before:animate-none data-[loaded=true]:after:opacity-0 before:animate-shimmer transition-background !duration-300";
const SKELETON_CONTENT =
  "opacity-0 group-data-[loaded=true]:opacity-100 transition-opacity motion-reduce:transition-none !duration-300";

const CARD =
  "group relative flex h-full min-h-fit w-full flex-col gap-3 rounded-3xl bg-zinc-800 p-4 outline-1 outline-zinc-800/70 transition-colors select-none cursor-pointer hover:bg-zinc-700/50";
const CARD_TOP = "flex items-start gap-3";
const CARD_ICON_TILE =
  "flex h-10 w-10 aspect-square shrink-0 items-center justify-center rounded-xl p-0";
const CARD_TEXT = "flex flex-1 flex-col min-w-0";
const CARD_TITLE = "text-base font-medium text-zinc-100 truncate";
const CARD_CATEGORY = "text-xs text-zinc-500";
const CARD_DESCRIPTION = "line-clamp-2 text-sm text-zinc-400 leading-relaxed";
const CARD_FOOTER = "mt-auto flex items-center justify-between pt-1";
const CARD_PLATFORM = "flex items-center gap-1.5";
const CARD_GAIA_AVATAR =
  "flex h-7 w-7 items-center justify-center overflow-hidden rounded-full bg-zinc-800 p-0.5";
const CARD_GAIA_NAME = "truncate text-xs text-zinc-400";
const CARD_CREATOR = "flex items-center gap-2";
const CARD_CREATOR_AVATAR =
  "flex h-6 w-6 items-center justify-center rounded-full overflow-hidden p-0";
const CARD_CREATOR_NAME = "text-xs text-zinc-500 truncate max-w-40";
const CARD_STATS = "flex items-center gap-4 text-xs text-zinc-500";
const CARD_STAT = "flex items-center gap-1";
const CARD_FALLBACK_ICON =
  "flex h-9 w-9 aspect-square items-center justify-center rounded-xl bg-zinc-700 text-sm font-medium text-zinc-300";

// `MarketplaceDirectory` and `HubPagination`.
const DIRECTORY = "mt-24";
const DIRECTORY_TITLE = "mb-8 text-2xl font-medium text-white";
const DIRECTORY_GRID = "mb-12 grid gap-12 md:grid-cols-2";
const DIRECTORY_LABEL = "mb-4 text-sm font-medium text-zinc-300";
const DIRECTORY_LIST = "columns-2 gap-x-6 text-sm sm:columns-3";
const DIRECTORY_ITEM = "mb-2 break-inside-avoid";
const DIRECTORY_LINK = "text-zinc-400 hover:text-white";
const HUB_NAV = "mt-4 mb-12 flex flex-wrap gap-2";
const HUB_ITEM =
  "flex h-8 min-w-8 items-center justify-center gap-1.5 rounded-lg px-3 text-sm font-medium transition";
const HUB_CURRENT = `${HUB_ITEM} bg-primary/10 text-primary`;
const HUB_LINK = `${HUB_ITEM} bg-zinc-800 text-zinc-400 hover:bg-zinc-700 hover:text-white`;

// ---------------------------------------------------------------------------
// Icons
// ---------------------------------------------------------------------------

/** One fill glyph, with the attributes gaia-icons sets on its `<svg>` root. */
const glyph = (
  h: MarketplaceH,
  name: string,
  size: number,
  className?: string,
) => {
  const data = MARKETPLACE_GLYPHS[name] ?? MARKETPLACE_GLYPHS.PackageOpenIcon;
  const base = h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size))
    .attr("height", String(size))
    .attr("viewBox", data.viewBox)
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round");
  const svg = className === undefined ? base : base.class(className);

  return svg.children(
    data.paths.map((d, index) =>
      h.path.key(String(index)).attr("d", d).attr("fill", "currentColor"),
    ),
  );
};

/**
 * `AutoInvertIcon`'s `next/image` output, as a plain image: raster logos keep
 * the 3x intrinsic size with a pinned 28px box, SVGs load unoptimized at 28.
 */
const imageIcon = (h: MarketplaceH, src: string, alt: string, size: number) =>
  src.toLowerCase().endsWith(".svg")
    ? h.img
        .attr("alt", alt)
        .attr("width", String(size))
        .attr("height", String(size))
        .attr("src", src)
        .class("aspect-square rounded-[18%] object-contain")
    : h.img
        .attr("alt", alt)
        .attr("width", String(size * 3))
        .attr("height", String(size * 3))
        .attr("src", src)
        .class("aspect-square rounded-[18%] object-contain")
        .style({ width: `${size}px`, height: `${size}px` });

/** HeroUI's `ChevronDownIcon` inside the Select trigger. */
const selectorChevron = (h: MarketplaceH) =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attrs({ focusable: "false" } as Record<string, string>)
    .attr("height", "1em")
    .attr("role", "presentation")
    .attr("stroke", "currentColor")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .attr("stroke-width", "1.5")
    .attr("viewBox", "0 0 24 24")
    .attr("width", "1em")
    .attr("data-slot", "selectorIcon")
    .attr("data-open", "false")
    .class(SELECT_ICON)
    .children(h.path.attr("d", CHEVRON_DOWN_PATH));

/** `@heroui/shared-icons`' `ChevronIcon`, at the Pagination's 1em box. */
const paginationChevron = (h: MarketplaceH, className?: string) => {
  const base = h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attrs({ focusable: "false" } as Record<string, string>)
    .attr("height", "1em")
    .attr("role", "presentation")
    .attr("stroke", "currentColor")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .attr("stroke-width", "1.5")
    .attr("viewBox", "0 0 24 24")
    .attr("width", "1em");
  const svg = className === undefined ? base : base.class(className);

  return svg.children(h.path.attr("d", CHEVRON_LEFT_PATH));
};

const ellipsis = (h: MarketplaceH, className: string) =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attr("height", "1em")
    .attr("shape-rendering", "geometricPrecision")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .attr("stroke-width", "1.5")
    .attr("viewBox", "0 0 24 24")
    .attr("width", "1em")
    .class(className)
    .children(
      ELLIPSIS_DOTS.map((dot) =>
        h.circle
          .key(dot.cx)
          .attr("cx", dot.cx)
          .attr("cy", dot.cy)
          .attr("fill", "currentColor")
          .attr("r", "1"),
      ),
    );

const forward = (h: MarketplaceH, className: string, before: boolean) =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attrs({ focusable: "false" } as Record<string, string>)
    .attr("height", "1em")
    .attr("role", "presentation")
    .attr("shape-rendering", "geometricPrecision")
    .attr("stroke", "currentColor")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .attr("stroke-width", "1.5")
    .attr("viewBox", "0 0 24 24")
    .attr("width", "1em")
    .attr("data-before", before ? "true" : "false")
    .class(className)
    .children(
      FORWARD_PATHS.map((d, index) => h.path.key(String(index)).attr("d", d)),
    );

// ---------------------------------------------------------------------------
// Dates
// ---------------------------------------------------------------------------

const minutesInDay = 1440;
const minutesInMonth = 43200;
const minutesInAlmostTwoDays = 2520;

const compareAsc = (a: Date, b: Date): number =>
  a.getTime() === b.getTime() ? 0 : a.getTime() > b.getTime() ? 1 : -1;

const calendarMonths = (a: Date, b: Date): number =>
  (a.getFullYear() - b.getFullYear()) * 12 + (a.getMonth() - b.getMonth());

const isLastDayOfMonth = (date: Date): boolean =>
  date.getDate() ===
  new Date(date.getFullYear(), date.getMonth() + 1, 0).getDate();

/** `differenceInMonths` from date-fns v4. */
const differenceInMonths = (laterDate: Date, earlierDate: Date): number => {
  const sign = compareAsc(laterDate, earlierDate);
  const difference = Math.abs(calendarMonths(laterDate, earlierDate));
  if (difference < 1) return 0;

  const working = new Date(laterDate.getTime());
  if (working.getMonth() === 1 && working.getDate() > 27) working.setDate(30);
  working.setMonth(working.getMonth() - sign * difference);

  let isLastMonthNotFull = compareAsc(working, earlierDate) === -sign;
  if (
    isLastDayOfMonth(laterDate) &&
    difference === 1 &&
    compareAsc(laterDate, earlierDate) === 1
  ) {
    isLastMonthNotFull = false;
  }

  const result = sign * (difference - Number(isLastMonthNotFull));
  return result === 0 ? 0 : result;
};

const plural = (count: number, one: string, other: string): string =>
  count === 1 ? one : other.replace("{{count}}", String(count));

/**
 * `formatDistanceToNow(date, { addSuffix: false })` for the en-US locale, which
 * is what `PublicIntegrationCard` renders. The card appends " ago" itself.
 */
export const distanceToNow = (isoDate: string, now = Date.now()): string => {
  const then = new Date(isoDate);
  if (Number.isNaN(then.getTime())) return "";

  const nowDate = new Date(now);
  // `formatDistance` normalises to (the earlier date, the later date) before
  // it measures, whichever order the caller passed.
  const first = compareAsc(then, nowDate) > 0 ? nowDate : then;
  const second = compareAsc(then, nowDate) > 0 ? then : nowDate;

  const seconds = (second.getTime() - first.getTime()) / 1000;
  const offsetInSeconds =
    (first.getTimezoneOffset() * 60_000 - second.getTimezoneOffset() * 60_000) /
    1000;
  const minutes = Math.round((seconds - offsetInSeconds) / 60);

  if (minutes < 2) {
    return minutes === 0
      ? "less than a minute"
      : plural(minutes, "1 minute", "{{count}} minutes");
  }
  if (minutes < 45) return plural(minutes, "1 minute", "{{count}} minutes");
  if (minutes < 90) return "about 1 hour";
  if (minutes < minutesInDay) {
    const hours = Math.round(minutes / 60);
    return `about ${plural(hours, "1 hour", "{{count}} hours")}`;
  }
  if (minutes < minutesInAlmostTwoDays) return "1 day";
  if (minutes < minutesInMonth) {
    const days = Math.round(minutes / minutesInDay);
    return plural(days, "1 day", "{{count}} days");
  }
  if (minutes < minutesInMonth * 2) {
    const months = Math.round(minutes / minutesInMonth);
    return `about ${plural(months, "1 month", "{{count}} months")}`;
  }

  const months = differenceInMonths(second, first);
  if (months < 12) {
    const nearestMonth = Math.round(minutes / minutesInMonth);
    return plural(nearestMonth, "1 month", "{{count}} months");
  }

  const monthsSinceStartOfYear = months % 12;
  const years = Math.trunc(months / 12);
  if (monthsSinceStartOfYear < 3) {
    return `about ${plural(years, "1 year", "{{count}} years")}`;
  }
  if (monthsSinceStartOfYear < 9) {
    return `over ${plural(years, "1 year", "{{count}} years")}`;
  }
  return `almost ${plural(years + 1, "1 year", "{{count}} years")}`;
};

// ---------------------------------------------------------------------------
// Query
// ---------------------------------------------------------------------------

/**
 * `integrationsApi.getCommunityIntegrations`: `GET /integrations/community`
 * with the same `sort`, `category`, `search`, `limit` and `offset`.
 */
export class ListCommunityIntegrations extends Query.Service<ListCommunityIntegrations>()(
  "Marketplace/ListCommunityIntegrations",
  {
    args: {
      sort: Schema.Literals(["popular", "recent", "name"]),
      category: Schema.String,
      search: Schema.String,
      offset: Schema.Number,
    },
    success: CommunityListResponse,
    error: ApiError,
    staleTime: "30 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ sort, category, search, offset }) => {
        const query = new URLSearchParams({
          sort,
          limit: String(ITEMS_PER_PAGE),
          offset: String(offset),
        });
        if (category !== ALL_CATEGORIES) query.set("category", category);
        if (search !== "") query.set("search", search);
        return api.request(
          `/integrations/community?${query.toString()}`,
          { method: "GET" },
          CommunityListResponse,
        );
      };
    }),
  );
}

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const header = (h: MarketplaceH) =>
  h.div
    .class(HEADER)
    .children(
      h.h1.class(HEADER_TITLE).children("Integration Marketplace"),
      h.p
        .class(HEADER_COPY)
        .children(
          "GAIA's integration marketplace is the catalogue of tools GAIA can connect to. It combines native integrations such as Gmail, Slack, Notion, GitHub, and Google Calendar with community-built MCP servers that extend the assistant to other services. Each listing explains what the integration exposes and how to connect it to your account. Use the search field to find a tool by name, filter by category, and sort by popularity, recency, or name. The directory below lists the integrations alphabetically, with further pages linked at the bottom, so you can jump straight to a detail page. If a tool is missing, MCP is the extension path: build the server, publish it, and it can appear here for other users.",
        ),
    );

const categoryChip = (
  h: MarketplaceH,
  category: { readonly key: string; readonly label: string },
  selected: boolean,
) =>
  h.div
    .key(category.key)
    .attr("role", "button")
    .attr("tabindex", "0")
    .attr("aria-pressed", selected ? "true" : "false")
    .class(selected ? CHIP_SOLID : CHIP_FLAT)
    .on("click", MarketplaceMessage.PressedCategory({ category: category.key }))
    .on("keydown", ({ key }) =>
      key === "Enter" || key === " "
        ? MarketplaceMessage.PressedCategory({ category: category.key })
        : undefined,
    )
    .children(h.span.class(CHIP_CONTENT).children(category.label));

const sortValue = (sort: MarketplaceModel["sort"]): string =>
  SORT_OPTIONS.find((option) => option.key === sort)?.label ?? "Most Popular";

const sortSelect = (h: MarketplaceH, model: MarketplaceModel) =>
  h.div
    .attr("data-slot", "base")
    .attr("data-filled", "true")
    .attr("data-has-value", "true")
    .attr("data-has-label", "false")
    .attr("data-has-helper", "false")
    .attr("data-has-end-content", "false")
    .attr("data-invalid", "false")
    .attr("data-has-label-outside", "false")
    .class(SELECT_BASE)
    .children(
      h.div
        .attr("data-slot", "mainWrapper")
        .class(SELECT_MAIN_WRAPPER)
        .children(
          h.button
            .attr("data-slot", "trigger")
            .attr("data-open", "false")
            .attr("data-disabled", "false")
            .attr("data-focus", "false")
            .attr("data-pressed", "false")
            .attr("data-focus-visible", "false")
            .attr("data-hover", "false")
            .attr("aria-expanded", "false")
            .attr("aria-haspopup", "listbox")
            .attr("type", "button")
            .attr("tabindex", "0")
            .class(SELECT_TRIGGER)
            .children(
              h.div
                .attr("data-slot", "inner-wrapper")
                .class(SELECT_INNER_WRAPPER)
                .children(
                  h.span
                    .attr("data-slot", "value")
                    .class(SELECT_VALUE)
                    .children(sortValue(model.sort)),
                ),
              selectorChevron(h),
            ),
        ),
      h.select
        .attr("data-slot", "nativeSelect")
        .attr("aria-label", "Sort by")
        .value(model.sort)
        .class(NATIVE_SELECT)
        .on("change", ({ value: next }) =>
          MarketplaceMessage.SelectedSort({
            sort: next === "recent" || next === "name" ? next : "popular",
          }),
        )
        .children(
          SORT_OPTIONS.map((option) =>
            h.option
              .key(option.key)
              .attr("value", option.key)
              .children(option.label),
          ),
        ),
    );

const searchField = (h: MarketplaceH, model: MarketplaceModel) =>
  h.div
    .attr("data-slot", "base")
    .attr("data-filled", "true")
    .attr("data-filled-within", "true")
    .attr("data-focus-within", "false")
    .attr("data-focus-visible", "false")
    .attr("data-readonly", "false")
    .attr("data-focus", "false")
    .attr("data-hover", "false")
    .attr("data-required", "false")
    .attr("data-invalid", "false")
    .attr("data-disabled", "false")
    .attr("data-has-elements", "false")
    .attr("data-has-helper", "false")
    .attr("data-has-label", "false")
    .attr("data-has-value", "true")
    .attr("data-hidden", "false")
    .class(INPUT_BASE)
    .children(
      h.div
        .attr("data-slot", "main-wrapper")
        .class(INPUT_MAIN_WRAPPER)
        .children(
          h.div
            .attr("data-slot", "input-wrapper")
            .attr("data-hover", "false")
            .attr("data-focus-visible", "false")
            .attr("data-focus", "false")
            .class(INPUT_WRAPPER)
            .style({ cursor: "text" })
            .children(
              h.div
                .attr("data-slot", "inner-wrapper")
                .class(INPUT_INNER_WRAPPER)
                .children(
                  glyph(h, "SearchIcon", 24, "text-zinc-400"),
                  h.input
                    .attr("data-slot", "input")
                    .attr("data-filled", "false")
                    .attr("data-filled-within", "false")
                    .attr("data-has-start-content", "true")
                    .attr("data-has-end-content", "false")
                    .attr("data-type", "search")
                    .attr("aria-readonly", "false")
                    .attr("type", "search")
                    .attr("placeholder", "Search integrations...")
                    .value(model.search)
                    .class(INPUT_FIELD)
                    .on("input", ({ value }) =>
                      MarketplaceMessage.UpdatedSearchQuery({ query: value }),
                    ),
                ),
            ),
        ),
    );

const filters = (h: MarketplaceH, model: MarketplaceModel) =>
  h.div
    .class(FILTERS)
    .children(
      h.div
        .class(FILTERS_ROW)
        .children(
          h.div
            .class(CHIPS)
            .children(
              MARKETPLACE_CATEGORIES.map((category) =>
                categoryChip(h, category, model.category === category.key),
              ),
            ),
          h.div
            .class(CONTROLS)
            .children(sortSelect(h, model), searchField(h, model)),
        ),
    );

const formatCloneCount = (count: number): string =>
  count >= 1000 ? `${(count / 1000).toFixed(1)}k` : String(count);

/** The card's own `getCategoryLabel`, not the browse taxonomy's. */
const cardCategoryLabel = (category: string): string =>
  category.charAt(0).toUpperCase() + category.slice(1).toLowerCase();

/**
 * `IntegrationIcon`: a configured logo first (all platform ids are in the
 * logo map), then the integration's own icon URL, then the package-open
 * fallback. A failed `iconUrl` is remembered in the model and falls back the
 * way React's per-card `hasError` does.
 */
const cardIcon = (
  h: MarketplaceH,
  model: MarketplaceModel,
  integration: CommunityIntegration,
) => {
  const logo = integrationLogoPath(integration.integrationId);
  if (logo !== null)
    return imageIcon(h, logo, `${integration.integrationId} Icon`, 28);

  const iconUrl = integration.iconUrl;
  if (
    iconUrl !== null &&
    isRenderableIconSrc(iconUrl) &&
    !model.brokenIcons.includes(integration.integrationId)
  ) {
    return iconUrl.toLowerCase().endsWith(".svg")
      ? h.img
          .attr("src", iconUrl)
          .attr("alt", "Integration icon")
          .attr("width", "28")
          .attr("height", "28")
          .class(
            "aspect-square object-contain rounded-lg max-w-7 max-h-7 min-w-7 min-h-7",
          )
          .on("error", () =>
            MarketplaceMessage.FailedIcon({
              id: integration.integrationId,
            }),
          )
      : h.img
          .attr("src", iconUrl)
          .attr("alt", "Integration icon")
          .attr("width", "28")
          .attr("height", "28")
          .class(
            "aspect-square object-contain rounded-lg max-w-7 max-h-7 min-w-7 min-h-7",
          )
          .on("error", () =>
            MarketplaceMessage.FailedIcon({
              id: integration.integrationId,
            }),
          );
  }

  return h.div
    .class(CARD_FALLBACK_ICON)
    .children(glyph(h, "PackageOpenIcon", 24));
};

const card = (
  h: MarketplaceH,
  model: MarketplaceModel,
  integration: CommunityIntegration,
) =>
  h.a
    .key(integration.integrationId)
    .attr("href", `/marketplace/${integration.slug}`)
    .children(
      h.div.class(CARD).children(
        h.div
          .class(CARD_TOP)
          .children(
            h.div
              .class(CARD_ICON_TILE)
              .children(cardIcon(h, model, integration)),
            h.div
              .class(CARD_TEXT)
              .children(
                h.h3.class(CARD_TITLE).children(integration.name),
                h.span
                  .class(CARD_CATEGORY)
                  .children(cardCategoryLabel(integration.category)),
              ),
          ),
        h.p.class(CARD_DESCRIPTION).children(integration.description),
        h.div.class(CARD_FOOTER).children(
          integration.source === "platform"
            ? h.div
                .class(CARD_PLATFORM)
                .children(
                  h.div
                    .class(CARD_GAIA_AVATAR)
                    .children(
                      h.img
                        .attr("src", "/brand/gaia_logo.svg")
                        .attr("alt", "GAIA")
                        .attr("width", "100")
                        .attr("height", "100")
                        .class("object-contain"),
                    ),
                  h.span.class(CARD_GAIA_NAME).children("GAIA Team"),
                  glyph(h, "CheckmarkBadge01Icon", 15, "shrink-0 text-primary"),
                )
            : h.div.class(CARD_CREATOR).children(
                h.div.class(CARD_CREATOR_AVATAR).children(
                  integration.creator?.picture
                    ? h.img
                        .attr("src", integration.creator.picture)
                        .attr("alt", integration.creator.name ?? "Creator")
                        .attr("width", "100")
                        .attr("height", "100")
                        .class("rounded-full object-cover")
                    : glyph(h, "UserCircle02Icon", 24, "text-zinc-500"),
                ),
                h.span
                  .class(CARD_CREATOR_NAME)
                  .children(integration.creator?.name ?? "Community"),
              ),
          h.div
            .class(CARD_STATS)
            .children(
              integration.source === "platform"
                ? null
                : h.div
                    .class(CARD_STAT)
                    .children(
                      glyph(h, "GitForkIcon", 18),
                      h.span.children(formatCloneCount(integration.cloneCount)),
                    ),
              integration.publishedAt === null
                ? null
                : h.div
                    .class(CARD_STAT)
                    .children(
                      glyph(h, "DateTimeIcon", 18),
                      h.span.children(
                        `${distanceToNow(integration.publishedAt)} ago`,
                      ),
                    ),
            ),
        ),
      ),
    );

const skeleton = (h: MarketplaceH, className: string) =>
  h.div
    .class(`${SKELETON_BASE} ${className}`)
    .children(h.div.class(SKELETON_CONTENT).children());

const skeletonCard = (h: MarketplaceH, key: string) =>
  h.div
    .key(key)
    .class(
      "relative flex h-full min-h-fit w-full flex-col gap-3 rounded-3xl bg-zinc-800 p-4 outline-1 outline-zinc-800/70",
    )
    .children(
      h.div
        .class("flex items-start gap-3")
        .children(
          skeleton(h, "h-10 w-10 shrink-0 rounded-xl"),
          h.div
            .class("flex flex-1 flex-col gap-2 min-w-0")
            .children(
              skeleton(h, "h-5 w-3/4 rounded-lg"),
              skeleton(h, "h-3 w-1/3 rounded-lg"),
            ),
        ),
      h.div
        .class("flex flex-col gap-2")
        .children(
          skeleton(h, "h-4 w-full rounded-lg"),
          skeleton(h, "h-4 w-4/5 rounded-lg"),
        ),
      h.div
        .class("mt-auto flex items-center justify-between pt-1")
        .children(
          h.div
            .class("flex items-center gap-2")
            .children(
              skeleton(h, "h-6 w-6 rounded-full"),
              skeleton(h, "h-3 w-20 rounded-lg"),
            ),
          h.div
            .class("flex items-center gap-4")
            .children(
              skeleton(h, "h-3 w-12 rounded-lg"),
              skeleton(h, "h-3 w-16 rounded-lg"),
            ),
        ),
    );

const loadingState = (h: MarketplaceH) => [
  h.p.key("loading").class(COUNT).children("Loading..."),
  h.div
    .key("skeletons")
    .class(GRID)
    .children(
      Array.from({ length: 6 }, (_, index) =>
        skeletonCard(h, `skeleton-${index}`),
      ),
    ),
];

const emptyState = (h: MarketplaceH) =>
  h.div
    .class(EMPTY)
    .children(
      h.p.class(EMPTY_TITLE).children("No integrations found"),
      h.p.class(EMPTY_HINT).children("Try adjusting your search or filters"),
    );

// `usePagination` from @heroui/use-pagination with the defaults HeroUI passes.
const PAGINATION_SIBLINGS = 1;
const PAGINATION_BOUNDARIES = 1;
const PAGINATION_DOTS_JUMP = 5;

type PaginationItem = number | "dots" | "prev" | "next";

const range = (from: number, to: number): number[] =>
  Array.from(
    { length: Math.max(0, to - from + 1) },
    (_, index) => from + index,
  );

const paginationRange = (page: number, total: number): PaginationItem[] => {
  const siblings = PAGINATION_SIBLINGS;
  const boundaries = PAGINATION_BOUNDARIES;
  const totalPageNumbers = siblings * 2 + 3 + boundaries * 2;

  const pages =
    totalPageNumbers >= total
      ? range(1, total)
      : (() => {
          const leftSiblingIndex = Math.max(page - siblings, boundaries);
          const rightSiblingIndex = Math.min(
            page + siblings,
            total - boundaries,
          );
          const shouldShowLeftDots = leftSiblingIndex > boundaries + 2;
          const shouldShowRightDots =
            rightSiblingIndex < total - (boundaries + 1);

          if (!shouldShowLeftDots && shouldShowRightDots) {
            const leftItemCount = siblings * 2 + boundaries + 2;
            return [...range(1, leftItemCount), "dots" as const, total];
          }
          if (shouldShowLeftDots && !shouldShowRightDots) {
            const rightItemCount = boundaries + 1 + 2 * siblings;
            return [
              1,
              "dots" as const,
              ...range(total - rightItemCount, total),
            ];
          }
          return [
            1,
            "dots" as const,
            ...range(leftSiblingIndex, rightSiblingIndex),
            "dots" as const,
            total,
          ];
        })();

  return ["prev", ...pages, "next"];
};

const pageItem = (
  h: MarketplaceH,
  item: PaginationItem,
  index: number,
  page: number,
  total: number,
) => {
  if (item === "prev" || item === "next") {
    const disabled = item === "prev" ? page === 1 : page === total;
    const target = item === "prev" ? page - 1 : page + 1;
    return h.li
      .key(`${item}-${index}`)
      .attr("role", "button")
      .attr("tabindex", disabled ? "-1" : "0")
      .attr(
        "aria-label",
        `${item === "prev" ? "previous" : "next"} page button`,
      )
      .attr("aria-current", "false")
      .attr("aria-disabled", disabled ? "true" : "false")
      .attr("data-disabled", disabled ? "true" : "false")
      .attr("data-active", "false")
      .attr("data-focus", "false")
      .attr("data-hover", "false")
      .attr("data-pressed", "false")
      .attr("data-focus-visible", "false")
      .attr("data-slot", item)
      .class(PAGINATION_ARROW)
      .on("click", () =>
        disabled ? undefined : MarketplaceMessage.PressedPage({ page: target }),
      )
      .children(
        paginationChevron(h, item === "next" ? "rotate-180" : undefined),
      );
  }

  if (item === "dots") {
    const isBefore = index < paginationRange(page, total).indexOf(page);
    const target = isBefore
      ? Math.max(page - PAGINATION_DOTS_JUMP, 1)
      : Math.min(page + PAGINATION_DOTS_JUMP, total);
    return h.li
      .key(`dots-${index}`)
      .attr("role", "button")
      .attr("tabindex", "0")
      .attr("aria-label", "dots element")
      .attr("aria-current", "false")
      .attr("aria-disabled", "false")
      .attr("data-disabled", "false")
      .attr("data-active", "false")
      .attr("data-focus", "false")
      .attr("data-hover", "false")
      .attr("data-pressed", "false")
      .attr("data-focus-visible", "false")
      .attr("data-slot", "item")
      .class(`${PAGINATION_ITEM} group`)
      .on("click", () => MarketplaceMessage.PressedPage({ page: target }))
      .children(
        ellipsis(h, PAGINATION_ELLIPSIS),
        forward(h, PAGINATION_FORWARD, isBefore),
      );
  }

  const active = item === page;
  return h.li
    .key(`page-${item}`)
    .attr("role", "button")
    .attr("tabindex", "0")
    .attr("aria-label", `pagination item ${item}${active ? " active" : ""}`)
    .attr("aria-current", active ? "true" : "false")
    .attr("aria-disabled", "false")
    .attr("data-disabled", "false")
    .attr("data-active", active ? "true" : "false")
    .attr("data-focus", "false")
    .attr("data-hover", "false")
    .attr("data-pressed", "false")
    .attr("data-focus-visible", "false")
    .attr("data-slot", "item")
    .class(PAGINATION_ITEM)
    .on("click", () =>
      active ? undefined : MarketplaceMessage.PressedPage({ page: item }),
    )
    .children(String(item));
};

const pagination = (h: MarketplaceH, page: number, total: number) =>
  h.div.class(PAGINATION_CONTAINER).children(
    h.nav
      .attr("role", "navigation")
      .attr("aria-label", "pagination navigation")
      .attr("data-slot", "base")
      .attr("data-controls", "true")
      .attr("data-loop", "false")
      .attr("data-dots-jump", String(PAGINATION_DOTS_JUMP))
      .attr("data-total", String(total))
      .attr("data-active-page", String(page))
      .class(PAGINATION_BASE)
      .children(
        h.ul
          .attr("data-slot", "wrapper")
          .class(PAGINATION_WRAPPER)
          .children(
            paginationRange(page, total).map((item, index) =>
              pageItem(h, item, index, page, total),
            ),
          ),
      ),
  );

const loadedState = (
  h: MarketplaceH,
  model: MarketplaceModel,
  native: readonly CommunityIntegration[],
  integrations: readonly CommunityIntegration[],
  total: number,
) => {
  const displayTotal = native.length + total;
  const totalPages = Math.ceil(total / ITEMS_PER_PAGE);

  return [
    h.p
      .key("count")
      .class(COUNT)
      .children(
        `${displayTotal} integration${displayTotal !== 1 ? "s" : ""} found`,
      ),
    native.length === 0 && integrations.length === 0
      ? emptyState(h)
      : h.div
          .key("results")
          .class("contents")
          .children(
            h.div.class(GRID).children(
              model.page === 1
                ? native.map((item) => card(h, model, item))
                : [],
              integrations.map((item) => card(h, model, item)),
            ),
            totalPages > 1 ? pagination(h, model.page, totalPages) : null,
          ),
  ];
};

/**
 * `MarketplaceDirectory` and its `HubPagination`, shared with
 * `/marketplace/page/[page]`, which renders the same A-to-Z section under its
 * own H1. The page number is the directory page the route sliced.
 */
export const MarketplaceDirectorySection = <Msg>(
  h: H<Msg>,
  page: DirectoryPage,
  totalPages: number,
) =>
  h.section.class(DIRECTORY).children(
    h.h2.class(DIRECTORY_TITLE).children("All integrations"),
    h.div.class(DIRECTORY_GRID).children(
      page.sections.map((section) =>
        h.div
          .key(section.id)
          .attr("id", section.id)
          .children(
            h.h3.class(DIRECTORY_LABEL).children(section.label),
            h.ul.class(DIRECTORY_LIST).children(
              section.items.map((item) =>
                h.li
                  .key(item.slug)
                  .class(DIRECTORY_ITEM)
                  .children(
                    h.a
                      .attr("href", `/marketplace/${item.slug}`)
                      .class(DIRECTORY_LINK)
                      .children(item.name),
                  ),
              ),
            ),
          ),
      ),
    ),
    totalPages <= 1
      ? null
      : h.nav
          .attr("aria-label", "Integration directory pages")
          .class(HUB_NAV)
          .children(
            range(1, totalPages).map((pageNumber) =>
              pageNumber === page.page
                ? h.span
                    .key(String(pageNumber))
                    .attr("aria-current", "page")
                    .class(HUB_CURRENT)
                    .children(String(pageNumber))
                : h.a
                    .key(String(pageNumber))
                    .attr(
                      "href",
                      pageNumber === 1
                        ? "/marketplace"
                        : `/marketplace/page/${pageNumber}`,
                    )
                    .attr("aria-label", `Integration directory, page ${pageNumber}`)
                    .class(HUB_LINK)
                    .children(String(pageNumber)),
            ),
          ),
  );

const marketplaceDirectory = (
  h: MarketplaceH,
  directory: MarketplaceProps["directory"],
  totalPages: number,
) =>
  directory === null
    ? null
    : MarketplaceDirectorySection(h, directory, totalPages);

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const MarketplacePageDef = Html.component({
  name: "MarketingMarketplacePage",
  props: MarketplaceProps,
  model: MarketplaceModel,
  message: MarketplaceMessage,
  queries: {
    community: {
      query: ListCommunityIntegrations,
      args: ({ model }) => ({
        sort: model.sort,
        category: model.category,
        search: model.search,
        offset: (model.page - 1) * ITEMS_PER_PAGE,
      }),
      debounce: "300 millis",
    },
  },
});

const EMPTY_PAGE: typeof CommunityListResponse.Type = {
  integrations: [],
  total: 0,
  has_more: false,
};

/** `filteredNativeIntegrations` from marketplace/client.tsx. */
const filterNative = (
  native: readonly CommunityIntegration[],
  model: MarketplaceModel,
): readonly CommunityIntegration[] => {
  const query = model.search.toLowerCase();
  return native.filter((integration) => {
    const matchesCategory =
      model.category === ALL_CATEGORIES ||
      integration.category === model.category;
    const matchesSearch =
      model.search === "" ||
      integration.name.toLowerCase().includes(query) ||
      integration.description.toLowerCase().includes(query);
    return matchesCategory && matchesSearch;
  });
};

export const MarketplacePageNoDeps = MarketplacePageDef.make({
  init: ($) => ({
    search: $.props.initialSearch,
    category: $.props.initialCategory,
    sort: "popular",
    page: 1,
    brokenIcons: [],
  }),

  update: {
    UpdatedSearchQuery: ($, { query }) => $.evolve({ search: query, page: 1 }),
    PressedCategory: ($, { category }) => $.evolve({ category, page: 1 }),
    SelectedSort: ($, { sort }) => $.evolve({ sort, page: 1 }),
    PressedPage: ($, { page }) => $.evolve({ page }),
    FailedIcon: ($, { id }) =>
      $.model.brokenIcons.includes(id)
        ? $.model
        : $.evolve({ brokenIcons: [...$.model.brokenIcons, id] }),
  },

  view: (h, model) => {
    const loaded = AsyncResult.match(h.queries.community, {
      onInitial: () => undefined,
      onFailure: () => EMPTY_PAGE,
      onSuccess: ({ value }) => value,
    });
    const page = loaded ?? EMPTY_PAGE;
    const native = filterNative(h.props.native, model);

    return h.div
      .class("contents")
      .children(
        header(h),
        filters(h, model),
        h.h2.class("sr-only").children("Integrations"),
        loaded === undefined
          ? loadingState(h)
          : loadedState(h, model, native, page.integrations, page.total),
        marketplaceDirectory(h, h.props.directory, h.props.directoryTotalPages),
      );
  },
});

export const MarketplacePage = MarketplacePageNoDeps.pipe(
  Component.provide([ListCommunityIntegrations.layer]),
);
