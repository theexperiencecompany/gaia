import type { View } from "@effect/ui";
import { Command, Component, UiSchema } from "@effect/ui";
import { Html, Markdown, MarkdownParser } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Schema } from "effect";
import {
  WORKFLOW_ICON_ALIASES,
  WORKFLOW_ICON_SHAPES,
  WORKFLOW_TOOL_ICONS,
} from "../workflows/workflowIconData.generated";
import { DETAIL_GLYPHS, detailGlyph } from "./detailIcons";
import { heroBreadcrumbs } from "./heroBreadcrumbs";
import { type CommunityIntegration, distanceToNow } from "./MarketplacePage";
import {
  integrationLogoPath,
  isRenderableIconSrc,
  MARKETPLACE_GLYPHS,
} from "./marketplaceIcons";

/**
 * `/marketplace/[slug]`, ported 1:1 from
 * `apps/web/src/app/[locale]/(landing)/marketplace/[slug]/page.tsx` and
 * `client.tsx` plus its children: `PageBreadcrumbs`, `IntegrationHeader`,
 * `IntegrationMetaBar`, `IntegrationUseCases`, `IntegrationToolsCard` /
 * `ToolCard` / `ToolDescription`, `IntegrationRelatedWorkflows`,
 * `IntegrationRichContent` (with `FAQAccordion`), `IntegrationRelatedIntegrations`
 * (`PublicIntegrationCard`), `IntegrationAutomateGuides`, `DocsGuidesSection`,
 * `ShareButton` and `RaisedButton`.
 *
 * The React route loads the integration with `getPublicIntegration(slug)` and
 * the related lists on the server, so the branch hands the same objects over
 * as props: no query, and the two branches cannot drift. A slug the API does
 * not know is still `notFound()` at the route, exactly as before.
 *
 * Classes are the ones `@heroui/theme` resolves for each call site:
 * `avatar({ size: "sm" })`, `card()` with the tools card's overrides,
 * `button({ variant: "flat" })` and `button({ variant: "flat", color: "primary" })`,
 * plus `RaisedButton`'s cva output with its custom colour. `next/image` is a
 * plain `<img>` at the same `src` and box; `next/link` is the `<a href>` it
 * renders.
 *
 * Not ported, all listed in the route report:
 *
 * - "Add to your GAIA": the resting button (label, spinner branch, raised
 *   styling) is the same DOM, but the auth check, `/connect` and
 *   `/public/{id}/add` calls, the OAuth redirect and the bearer-token modal stay
 *   React, so pressing it does nothing in this branch.
 * - `ToolCard`'s "View more" appears when the two-line clamp truncates the
 *   description; without layout measurement the port shows it when the copy is
 *   longer than `TOOL_CLAMP_CHARS` characters.
 * - The workflow cards' step icons read the shared tool-icon catalog, which the
 *   React card resolves through `useIntegrationLookup`; the port uses the
 *   vendored `WORKFLOW_TOOL_ICONS` / `WORKFLOW_ICON_SHAPES` data.
 * - Hover-only surfaces (the GAIA Team tooltip, the URL preview on markdown
 *   links) and the Copy/Share toasts stay React.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const IntegrationTool = Schema.Struct({
  name: Schema.String,
  description: Schema.optional(Schema.NullOr(Schema.String)),
});

const IntegrationCreator = Schema.Struct({
  name: Schema.optional(Schema.NullOr(Schema.String)),
  picture: Schema.optional(Schema.NullOr(Schema.String)),
});

const HowItWorksStep = Schema.Struct({
  title: Schema.String,
  body: Schema.String,
});

const IntegrationFaq = Schema.Struct({
  question: Schema.String,
  answer: Schema.String,
});

const IntegrationContent = Schema.Struct({
  useCases: Schema.optional(Schema.NullOr(Schema.Array(Schema.String))),
  howItWorks: Schema.optional(Schema.NullOr(Schema.Array(HowItWorksStep))),
  faqs: Schema.optional(Schema.NullOr(Schema.Array(IntegrationFaq))),
});

/** `PublicIntegrationDetailResponse`, as the detail page reads it. */
const PublicIntegration = Schema.Struct({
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
  authType: Schema.optional(Schema.NullOr(Schema.String)),
  source: Schema.optional(Schema.NullOr(Schema.String)),
  content: Schema.optional(Schema.NullOr(IntegrationContent)),
});

export type PublicIntegration = typeof PublicIntegration.Type;

/** One related workflow, as `UnifiedWorkflowCard` renders it. */
const RelatedWorkflow = Schema.Struct({
  id: Schema.String,
  slug: Schema.String,
  title: Schema.String,
  description: Schema.String,
  icon: Schema.optional(Schema.NullOr(Schema.String)),
  icon_color: Schema.optional(Schema.NullOr(Schema.String)),
  steps: Schema.Array(Schema.Struct({ category: Schema.String })),
  creator: Schema.optional(
    Schema.NullOr(
      Schema.Struct({
        id: Schema.optional(Schema.NullOr(Schema.String)),
        name: Schema.optional(Schema.NullOr(Schema.String)),
        avatar: Schema.optional(Schema.NullOr(Schema.String)),
      }),
    ),
  ),
  total_executions: Schema.optional(Schema.NullOr(Schema.Number)),
});

export type RelatedWorkflow = typeof RelatedWorkflow.Type;

const AutomateCombo = Schema.Struct({
  slug: Schema.String,
  toolA: Schema.String,
  toolB: Schema.String,
  tagline: Schema.String,
});

const DocsGuide = Schema.Struct({
  title: Schema.String,
  url: Schema.String,
});

const MarketplaceDetailProps = Schema.Struct({
  integration: PublicIntegration,
  relatedIntegrations: Schema.Array(
    Schema.Unknown as Schema.Codec<CommunityIntegration>,
  ),
  relatedWorkflows: Schema.Array(RelatedWorkflow),
  automateCombos: Schema.Array(AutomateCombo),
  docsGuides: Schema.Array(DocsGuide),
  comparisonSlug: Schema.optional(Schema.NullOr(Schema.String)),
  alternativeSlug: Schema.optional(Schema.NullOr(Schema.String)),
  /** `siteConfig.url` + `/marketplace/{integrationId}`, the Share copy. */
  shareUrl: Schema.String,
});

export type MarketplaceDetailProps = typeof MarketplaceDetailProps.Type;

const MarketplaceDetailModel = Schema.Struct({
  openFaq: Schema.NullOr(Schema.String),
  expandedTools: Schema.Array(Schema.String),
  copied: Schema.Boolean,
});

export type MarketplaceDetailModel = typeof MarketplaceDetailModel.Type;

export const MarketplaceDetailMessage = UiSchema.TaggedEnum({
  PressedFaq: { question: Schema.String },
  ToggledTool: { name: Schema.String },
  PressedShare: {},
  CopiedLink: {},
  CopyFailed: {},
});

type MarketplaceDetailH = H<typeof MarketplaceDetailMessage.Type>;

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

const PAGE = "relative";
const VIEWPORT =
  "flex min-h-screen w-screen justify-center overflow-y-auto pt-34 pb-20 relative z-1";
const CONTAINER = "container mx-auto w-full max-w-5xl space-y-5 px-4 sm:px-6";

// IntegrationHeader
const HEADER =
  "flex w-full flex-col items-start justify-between gap-4 sm:flex-row sm:gap-2";
const HEADER_TEXT = "flex-1 space-y-2";
const HEADER_TITLE_ROW = "flex items-center gap-4";
const HEADER_ICON_BOX =
  "flex max-w-12 min-w-12 min-h-12 max-h-12 items-center justify-center rounded-lg overflow-hidden";
const HEADER_FALLBACK_ICON =
  "flex h-16 w-16 aspect-square items-center justify-center rounded-xl bg-zinc-700 font-medium text-zinc-300";
const HEADER_TITLE = "text-5xl font-medium text-foreground";
const HEADER_DESCRIPTION =
  "text-lg leading-relaxed text-zinc-500 max-w-5xl mt-6";
const HEADER_ACTIONS = "flex items-center gap-3";

// `button({ variant: "flat" })` with the call site's "font-light text-zinc-400".
const SHARE_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 data-[hover=true]:opacity-hover font-light text-zinc-400";

/**
 * `RaisedButton`'s cva base at its default size, then `cn()` with the custom
 * colour's hover overrides and the call site's "shrink-0".
 */
const RAISED_BUTTON =
  "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 rounded-xl before:rounded-xl hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80 shrink-0";

/** `RaisedButton`'s inline styles for `color="#00bbff"`. */
const RAISED_STYLE = {
  backgroundColor: "#00bbff",
  color: "#000000",
  borderColor: "rgba(0, 187, 255, 0.5)",
  "--hover-bg": "rgba(0, 187, 255, 0.9)",
  "--border": "rgba(255, 255, 255, 0.6)",
  "--gradient": "rgba(255, 255, 255, 0.3)",
  "--shadow-color": "rgba(0, 187, 255, 0.2)",
  boxShadow: "0 4px 5px 0px var(--shadow-color)",
  transition: "all 0.2s ease-in-out",
} as const;

// IntegrationMetaBar
const META_BAR = "flex flex-wrap items-start gap-4";
const META_CARD =
  "flex items-center gap-2 rounded-xl bg-zinc-900/50 backdrop-blur-md px-4 py-3";
const META_LABEL = "text-xs text-zinc-500";
const META_VALUE = "text-sm text-zinc-300";
const META_VALUE_ROW = "flex items-center gap-1 text-sm text-zinc-300";
const META_GAIA_AVATAR =
  "flex h-8 w-8 items-center justify-center overflow-hidden";

// Section cards
const SECTION = "rounded-3xl bg-zinc-900/50 backdrop-blur-md p-8 space-y-6";
const SECTION_TITLE = "text-2xl font-medium text-foreground mb-2";
const SECTION_COPY = "text-zinc-400 text-sm leading-relaxed";

// IntegrationToolsCard
const TOOLS_CARD =
  "flex flex-col relative overflow-hidden h-auto text-foreground box-border outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 shadow-medium transition-transform-background motion-reduce:transition-none bg-zinc-900/50 backdrop-blur-md outline-0 border-none rounded-3xl";
const TOOLS_HEADER =
  "flex p-3 z-10 w-full justify-start items-center shrink-0 overflow-inherit color-inherit subpixel-antialiased rounded-t-large";
const TOOLS_BODY =
  "relative flex w-full p-3 flex-auto flex-col place-content-inherit align-items-inherit h-auto break-words text-left overflow-y-auto subpixel-antialiased";
const TOOLS_SCROLL =
  "overflow-y-auto data-[top-scroll=true]:[mask-image:linear-gradient(0deg,#000_calc(100%_-_var(--scroll-shadow-size)),transparent)] data-[bottom-scroll=true]:[mask-image:linear-gradient(180deg,#000_calc(100%_-_var(--scroll-shadow-size)),transparent)] data-[top-bottom-scroll=true]:[mask-image:linear-gradient(#000,#000,transparent_0,#000_var(--scroll-shadow-size),#000_calc(100%_-_var(--scroll-shadow-size)),transparent)] max-h-100";
const TOOLS_EMPTY =
  "flex flex-col items-center justify-center py-8 text-center";
const TOOLS_EMPTY_ICON = "text-foreground-300 mb-4";
const TOOLS_EMPTY_COPY = "text-foreground-400 max-w-md text-sm";
const TOOLS_GRID = "grid grid-cols-2 gap-4";

const TOOL_CARD = "rounded-xl bg-zinc-800/50 p-3";
const TOOL_NAME = "font-medium text-zinc-200";
const TOOL_DESCRIPTION_BASE = "text-sm text-zinc-400";
// `button({ variant: "light", size: "sm", radius: "full" })` with the call
// site's "mt-1 h-auto min-w-0 px-2 py-1 text-xs text-zinc-500 ...".
const TOOL_TOGGLE =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 gap-2 rounded-full [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-transparent mt-1 h-auto min-w-0 px-2 py-1 text-xs text-zinc-500 data-[hover=true]:bg-transparent data-[hover=true]:text-zinc-300";

/**
 * The character count above which a tool description's two-line clamp is
 * assumed to truncate; see the header's "not ported" note.
 */
const TOOL_CLAMP_CHARS = 120;

// IntegrationRelatedWorkflows, section variant
const WORKFLOW_SECTION =
  "rounded-3xl bg-zinc-900/50 backdrop-blur-md p-8 space-y-6";
const WORKFLOW_GRID = "grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3";
const WORKFLOW_CARD =
  "group relative z-1 flex h-full min-h-fit w-full flex-col gap-2 rounded-3xl outline-1 bg-zinc-800 outline-zinc-800/70 p-4 transition-all select-none";
const WORKFLOW_LINK = "absolute inset-0 z-[1] rounded-3xl";
const WORKFLOW_TOP = "flex items-start justify-between";
const WORKFLOW_ICONS_ROW = "flex items-center gap-2";
const WORKFLOW_RIGHT = "flex items-center gap-2";
const WORKFLOW_TITLE = "line-clamp-2 text-lg font-medium";
const WORKFLOW_DESCRIPTION =
  "mt-1 line-clamp-2 min-h-8 flex-1 text-xs text-zinc-500";
const WORKFLOW_FOOTER = "mt-auto";
const WORKFLOW_FOOTER_ROW = "mt-1 flex items-center justify-between gap-2";
const WORKFLOW_BYLINE = "min-w-0 space-y-1";
const WORKFLOW_CREATOR = "flex items-center gap-1.5";
const WORKFLOW_CREATOR_AVATAR =
  "flex h-6 w-6 items-center justify-center overflow-hidden rounded-full";
const WORKFLOW_CREATOR_NAME = "truncate text-xs text-zinc-400";
const WORKFLOW_EXECUTIONS = "flex items-center gap-1 text-xs text-zinc-500";
const WORKFLOW_ACTIONS = "flex items-center gap-3";
// `button({ variant: "solid", size: "sm", color: "primary" })` with
// "font-medium rounded-xl".
const WORKFLOW_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-3 min-w-16 h-8 text-tiny gap-2 [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-primary text-primary-foreground data-[hover=true]:opacity-hover font-medium rounded-xl";

const VIEW_MORE_CARD =
  "group flex min-h-[180px] w-full flex-col items-center justify-center gap-2 rounded-3xl border-3 border-dashed border-zinc-700/60 bg-transparent text-zinc-400 transition-colors hover:border-transparent hover:bg-zinc-800 hover:text-zinc-100";
const VIEW_MORE_ICON =
  "transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5";
const VIEW_MORE_LABEL = "text-sm font-medium";

// IntegrationRichContent
const RICH = "space-y-12 mt-4";
const STEPS = "space-y-4";
const STEP = "flex gap-5";
const STEP_NUMBER_WRAP = "flex-shrink-0 flex items-start pt-0.5";
const STEP_NUMBER =
  "h-8 w-8 rounded-full bg-[#00bbff]/10 flex items-center justify-center text-[#00bbff] text-sm font-semibold";
const STEP_TITLE = "text-zinc-200 font-medium text-sm mb-1";
const STEP_BODY = "text-zinc-400 text-sm leading-relaxed";
const FAQ_SECTION = "rounded-3xl bg-zinc-900/50 backdrop-blur-md p-8 space-y-4";
const CTA_SECTION =
  "rounded-3xl bg-gradient-to-br from-zinc-900/70 to-zinc-900/40 backdrop-blur-md p-8 space-y-4";
const CTA_TITLE = "text-2xl font-medium text-foreground";
const CTA_COPY = "text-zinc-400 text-sm leading-relaxed max-w-2xl";
// `button({ variant: "flat", color: "primary" })`, default size/radius.
const CTA_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-primary/20 text-primary-600 data-[hover=true]:opacity-hover";
const CROSS_LINKS =
  "space-y-2 border-t border-zinc-800/50 pt-4 text-sm text-zinc-500";
const CROSS_LINK =
  "text-zinc-400 underline underline-offset-2 hover:text-zinc-200";

// Accordion (FAQAccordion: variant "light", className "p-0!", first open).
const ACCORDION = "px-2 w-full p-0!";
const ACCORDION_TRIGGER =
  "flex py-4 w-full h-full gap-3 items-center tap-highlight-transparent outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 transition-opacity";
const ACCORDION_INDICATOR =
  "text-default-400 transition-transform rotate-0 data-[open=true]:-rotate-90 rtl:-rotate-180 rtl:data-[open=true]:-rotate-90";
const ACCORDION_TITLE = "text-foreground text-lg font-medium";
const ACCORDION_CONTENT = "py-2 text-base text-zinc-400 font-light pb-4";
const ACCORDION_DIVIDER = "shrink-0 bg-divider border-none w-full h-divider";

// Related integrations / automate combos
const RELATED_GRID = "grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3";
const COMBO_CARD =
  "group rounded-3xl bg-zinc-800 p-4 transition-colors select-none hover:bg-zinc-700/50";
const COMBO_TITLE =
  "mb-1 text-base font-medium text-zinc-100 group-hover:text-primary";
const COMBO_COPY = "line-clamp-2 text-sm leading-relaxed text-zinc-400";

// DocsGuidesSection with headingClassName "mb-2 text-2xl font-medium text-foreground".
const DOCS_SECTION = "mb-16";
const DOCS_TITLE = "mb-2 text-2xl font-medium text-foreground";
const DOCS_GRID = "grid gap-4 sm:grid-cols-2";
const DOCS_CARD =
  "group rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50";
const DOCS_CARD_TITLE =
  "mb-2 text-lg font-medium text-white transition-colors group-hover:text-primary";
const DOCS_CARD_COPY = "text-sm leading-relaxed text-zinc-400";

// Cards (PublicIntegrationCard), as `/marketplace`'s grid paints them.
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

// ---------------------------------------------------------------------------
// Icons
// ---------------------------------------------------------------------------

/** `getToolCategoryIcon`'s image branch (`AutoInvertIcon`). */
const imageIcon = <M>(h: H<M>, src: string, alt: string, size: number) =>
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

/** `IntegrationIcon`'s header tile at 48px, or its package-open fallback. */
const IntegrationIcon = (
  h: MarketplaceDetailH,
  integration: PublicIntegration,
) => {
  const logo = integrationLogoPath(integration.integrationId);
  if (logo !== null) {
    return imageIcon(h, logo, `${integration.integrationId} Icon`, 48);
  }

  const iconUrl = integration.iconUrl;
  if (iconUrl !== null && isRenderableIconSrc(iconUrl)) {
    return imageIcon(h, iconUrl, `${integration.integrationId} Icon`, 48);
  }

  return h.div
    .class(HEADER_FALLBACK_ICON)
    .children(glyph(h, "PackageOpenIcon", 48));
};

/** A filled glyph from the marketplace port's map or this page's additions. */
const glyph = <M>(
  h: H<M>,
  name: string,
  size: number,
  className?: string,
): View.Content<M, never> => {
  const data = DETAIL_GLYPHS[name] ?? MARKETPLACE_GLYPHS[name];
  const base = h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size))
    .attr("height", String(size))
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round");
  const svg = className === undefined ? base : base.class(className);

  return svg.children(
    (data?.paths ?? []).map((d, index) =>
      h.path.key(String(index)).attr("d", d).attr("fill", "currentColor"),
    ),
  ) as View.Content<M, never>;
};

/** HeroUI's `ChevronRightIcon`/`ChevronLeftIcon` shape for the accordion. */
const AccordionChevron = <M>(h: H<M>) =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attrs({ focusable: "false" } as Record<string, string>)
    .attr("height", "1em")
    .attr("role", "presentation")
    .attr("viewBox", "0 0 24 24")
    .attr("width", "1em")
    .children(
      h.path
        .attr("d", "M15.5 19l-7-7 7-7")
        .attr("stroke", "currentColor")
        .attr("stroke-linecap", "round")
        .attr("stroke-linejoin", "round")
        .attr("stroke-width", "1.5"),
    );

// ---------------------------------------------------------------------------
// Tool names and descriptions
// ---------------------------------------------------------------------------

/** `formatToolName` from features/chat/utils/chatUtils.ts. */
export const formatToolName = (toolName: string): string =>
  toolName
    .toLowerCase()
    .replace(/_/g, " ")
    .replace(/-/g, " ")
    .replace(/\b\w/g, (char) => char.toUpperCase())
    .replace(/\s+tool$/i, "")
    .trim();

const nameToken = (name: string): string =>
  name.toLowerCase().replace(/[^a-z0-9]/g, "");

const escapeRegExp = (value: string): string =>
  value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

const FUNCTION_WORDS =
  "a|an|the|and|or|but|for|to|in|on|from|with|by|at|of|as|using|via|within|into|about|when|where|which|that|is|are|was|were|be|been|will|would|can|could|should|must|may|might";
const FUNCTION_WORD = new RegExp(`^(?:${FUNCTION_WORDS})$`, "i");

const indefiniteArticle = (word: string): "a" | "an" => {
  if (/^us/i.test(word)) return "a";
  if (/^eu/i.test(word)) return "a";
  return /^[aeiou]/i.test(word) ? "an" : "a";
};

/** `displayToolName` from marketplace/[slug]/toolCopy.ts. */
export const displayToolName = (
  toolName: string,
  integrationName: string,
): string => {
  const prefix = nameToken(integrationName);
  const words = toolName.split("_").filter(Boolean);
  let consumed = "";
  let end = 0;
  while (end < words.length) {
    const next = consumed + words[end].toLowerCase();
    if (!prefix.startsWith(next)) break;
    consumed = next;
    end += 1;
    if (consumed === prefix) break;
  }
  if (consumed !== prefix || end === words.length) {
    return formatToolName(toolName);
  }
  return formatToolName(words.slice(end).join("_"));
};

/** `displayToolDescription` from marketplace/[slug]/toolCopy.ts. */
export const displayToolDescription = (
  description: string,
  integrationName: string,
): string => {
  if (description === "") return description;
  const name = escapeRegExp(integrationName);
  const startsWithName = new RegExp(`^\\s*${name}\\b`, "i").test(description);

  const cleaned = description
    .replace(new RegExp(`\\bthe\\s+${name}\\s+API\\b`, "gi"), "the API")
    .replace(new RegExp(`\\b${name}\\s+API\\b`, "gi"), "the API")
    .replace(new RegExp(`\\b${name}'s\\b`, "gi"), "its")
    .replace(
      new RegExp(
        `\\b(in|on|from|to|with|by|at|of|via|within|into)\\s+${name}\\s+(?=(?:${FUNCTION_WORDS})\\b)`,
        "gi",
      ),
      "",
    )
    .replace(
      new RegExp(
        `\\b(a|an)\\s+${name}\\s+(?!(?:Actions|Pages|Codespaces?|Enterprise|Business|Connect|RTM)\\b)([A-Za-z]+)`,
        "gi",
      ),
      (_match, _article: string, next: string) =>
        `${indefiniteArticle(next)} ${next}`,
    )
    .replace(
      new RegExp(`\\b${name}\\b\\s+`, "gi"),
      (match, offset: number, full: string) => {
        const nextWord = full
          .slice(offset + match.length)
          .match(/^[A-Za-z]+/)?.[0];
        return nextWord &&
          /^[a-z]/.test(nextWord) &&
          !FUNCTION_WORD.test(nextWord)
          ? ""
          : match;
      },
    )
    .replace(/\s+/g, " ")
    .replace(/\s+([,.;:!?])/g, "$1")
    .trim();

  if (!startsWithName || cleaned === "") return cleaned;
  return cleaned.charAt(0).toUpperCase() + cleaned.slice(1);
};

// ---------------------------------------------------------------------------
// Share
// ---------------------------------------------------------------------------

/** `copyText(shareUrl)`; React's 2s "Copied link" reset and toast stay there. */
export class CopyShareLink extends Command.Service<CopyShareLink>()(
  "Marketing/CopyShareLink",
  {
    args: { url: Schema.String },
    success: MarketplaceDetailMessage,
  },
) {
  static readonly layer = this.toLayer(({ url }: { readonly url: string }) =>
    Effect.tryPromise({
      try: () => navigator.clipboard.writeText(url),
      catch: () => undefined,
    }).pipe(
      Effect.match({
        onSuccess: () => MarketplaceDetailMessage.CopiedLink(),
        onFailure: () => MarketplaceDetailMessage.CopyFailed(),
      }),
    ),
  );
}

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const categoryLabel = (category: string): string =>
  category.charAt(0).toUpperCase() + category.slice(1).toLowerCase();

const formatCloneCount = (count: number): string =>
  count >= 1000 ? `${(count / 1000).toFixed(1)}k` : String(count);

const toolMarkdownViews = <M>(): Partial<Markdown.Views<M>> => ({
  Paragraph: (h, _paragraph, content) =>
    h.p.class("mb-2 last:mb-0").children(content),
  InlineCode: (h, code) =>
    h.code.class("font-mono text-zinc-300").children(code.value),
  CodeBlock: (h, block) =>
    h.pre
      .class("mb-2 whitespace-pre-wrap last:mb-0")
      .children(h.code.class("font-mono text-zinc-300").children(block.value)),
  List: (h, list, items) =>
    (list.isOrdered ? h.ol : h.ul)
      .class(
        list.isOrdered
          ? "mb-2 list-decimal pl-4 last:mb-0"
          : "mb-2 list-disc pl-4 last:mb-0",
      )
      .children(items),
  ListItem: (h, _item, blocks) => h.li.children(blocks),
  Heading: (h, _heading, content) =>
    h.p.class("mb-2 font-medium text-zinc-300 last:mb-0").children(content),
  // `unwrapDisallowed` keeps a link's text and drops the anchor.
  Link: (h, _link, content) => h.span.children(content),
  Image: (h, image) => h.span.children(image.alt),
  Strong: (h, _strong, content) => h.strong.children(content),
  Emphasis: (h, _emphasis, content) => h.em.children(content),
  HardBreak: (h) => h.br,
});

/** `ToolDescription`: markdown restricted to prose elements. */
const ToolDescription = (h: MarketplaceDetailH, markdown: string) =>
  Markdown.viewBlocks(h, MarkdownParser.parseMarkdown(markdown), {
    views: toolMarkdownViews(),
  });

const ToolCardView = (
  h: MarketplaceDetailH,
  tool: {
    readonly name: string;
    readonly description?: string | null | undefined;
  },
  integrationName: string,
  expanded: boolean,
) => {
  const label = displayToolName(tool.name, integrationName);
  const description = tool.description ?? null;
  const copy =
    description === null
      ? null
      : displayToolDescription(description, integrationName);
  const clamped =
    copy === null
      ? false
      : copy.length > TOOL_CLAMP_CHARS && copy.includes("\n") === false;

  return h.div
    .key(tool.name)
    .class(TOOL_CARD)
    .children(
      h.p.class(TOOL_NAME).children(label),
      copy === null
        ? null
        : [
            h.div
              .class(
                expanded
                  ? TOOL_DESCRIPTION_BASE
                  : `${TOOL_DESCRIPTION_BASE} line-clamp-2`,
              )
              .children(ToolDescription(h, copy)),
            clamped || expanded
              ? h.button
                  .attr("type", "button")
                  .attr("tabindex", "0")
                  .attr("data-react-aria-pressable", "true")
                  .class(TOOL_TOGGLE)
                  .on(
                    "click",
                    MarketplaceDetailMessage.ToggledTool({ name: tool.name }),
                  )
                  .children(expanded ? "View less" : "View more")
              : null,
          ],
    );
};

const metaCard = (
  h: MarketplaceDetailH,
  icon: View.Content<typeof MarketplaceDetailMessage.Type, never>,
  label: string,
  value: View.Content<typeof MarketplaceDetailMessage.Type, never>,
) =>
  h.div
    .class(META_CARD)
    .children(
      icon,
      h.div.children(h.div.class(META_LABEL).children(label), value),
    );

const integrationHeader = (
  h: MarketplaceDetailH,
  integration: PublicIntegration,
  copied: boolean,
) =>
  h.div.class(HEADER).children(
    h.div
      .class(HEADER_TEXT)
      .children(
        h.div
          .class(HEADER_TITLE_ROW)
          .children(
            h.div
              .class(HEADER_ICON_BOX)
              .children(IntegrationIcon(h, integration)),
            h.h1.class(HEADER_TITLE).children(integration.name),
          ),
        h.p
          .class(HEADER_DESCRIPTION)
          .children(
            integration.description === ""
              ? `Connect ${integration.name} to your AI assistant and automate your ${integration.category} workflows.`
              : integration.description,
          ),
      ),
    h.div.class(HEADER_ACTIONS).children(
      h.button
        .attr("type", "button")
        .attr("tabindex", "0")
        .attr("data-react-aria-pressable", "true")
        .class(SHARE_BUTTON)
        .on("click", MarketplaceDetailMessage.PressedShare())
        .children(
          glyph(h, copied ? "Tick02Icon" : "Copy01Icon", 18),
          copied ? "Copied link" : "Share",
        ),
      h.button
        .attr("type", "button")
        .attr("data-react-aria-pressable", "true")
        .class(RAISED_BUTTON)
        .style(RAISED_STYLE)
        .children("Add to your GAIA"),
    ),
  );

const integrationMetaBar = (
  h: MarketplaceDetailH,
  integration: PublicIntegration,
  isNative: boolean,
) => {
  const categoryCard = metaCard(
    h,
    glyph(h, "LayersIcon", 24, "text-zinc-400"),
    "Category",
    h.div
      .class(META_VALUE)
      .children(
        integration.category.charAt(0).toUpperCase() +
          integration.category.slice(1),
      ),
  );

  const creatorCard = isNative
    ? metaCard(
        h,
        h.div
          .class(META_GAIA_AVATAR)
          .children(
            h.img
              .attr("src", "/brand/gaia_logo.svg")
              .attr("alt", "GAIA")
              .attr("width", "100")
              .attr("height", "100")
              .class("object-contain"),
          ),
        "Created by",
        h.div
          .class(META_VALUE_ROW)
          .children(
            "GAIA Team",
            glyph(h, "CheckmarkBadge01Icon", 15, "text-primary"),
          ),
      )
    : metaCard(
        h,
        integration.creator?.picture
          ? h.span
              .class(
                "flex relative justify-center items-center box-border overflow-hidden align-middle z-0 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-tiny bg-default text-default-foreground rounded-full h-6 w-6",
              )
              .attr("tabindex", "-1")
              .children(
                h.img
                  .attr("src", integration.creator.picture)
                  .attr("width", "24")
                  .attr("height", "24")
                  .class(
                    "flex object-cover w-full h-full transition-opacity !duration-500 opacity-0 data-[loaded=true]:opacity-100",
                  ),
              )
          : glyph(h, "UserCircle02Icon", 24, "text-zinc-400"),
        "Created by",
        h.div
          .class(META_VALUE)
          .children(integration.creator?.name ?? "Unknown"),
      );

  const usersCard = metaCard(
    h,
    glyph(h, "GitForkIcon", 24, "text-zinc-400"),
    "Users",
    h.div.class(META_VALUE).children(String(integration.cloneCount)),
  );

  const authType = integration.authType ?? null;
  const authCard = metaCard(
    h,
    glyph(h, "LayersIcon", 24, "text-zinc-400"),
    "Auth",
    h.div
      .class(META_VALUE)
      .children(
        authType === "oauth"
          ? "OAuth"
          : authType === "bearer"
            ? "API Key"
            : "No Auth",
      ),
  );

  const publishedAt = integration.publishedAt;
  const publishedCard = metaCard(
    h,
    glyph(h, "DateTimeIcon", 24, "text-zinc-400"),
    "Published",
    h.div
      .class(META_VALUE)
      .children(
        publishedAt === null ? "N/A" : `${distanceToNow(publishedAt)} ago`,
      ),
  );

  return h.div
    .class(META_BAR)
    .children(
      categoryCard,
      creatorCard,
      isNative ? null : usersCard,
      isNative ? authCard : publishedCard,
    );
};

const integrationUseCases = (
  h: MarketplaceDetailH,
  integration: PublicIntegration,
) => {
  const useCases = integration.content?.useCases ?? [];
  if (useCases.length === 0) return null;

  return h.section.class(SECTION).children(
    h.div.children(
      h.h2.class(SECTION_TITLE).children("What you can do with GAIA"),
      h.p
        .class(SECTION_COPY)
        .children(
          "GAIA connects to it via MCP (Model Context Protocol) and exposes every action as a natural-language command. Tell GAIA what you want and it handles the rest, automatically.",
        ),
    ),
    h.ul.class("space-y-3").children(
      useCases.map((useCase) =>
        h.li
          .key(useCase)
          .class("flex items-start gap-3 text-zinc-300 text-sm")
          .children(
            detailGlyph(
              h,
              "CheckmarkCircleIcon",
              20,
              "mt-0.5 flex-shrink-0 h-5 w-5 text-[#00bbff]",
            ),
            useCase,
          ),
      ),
    ),
  );
};

const integrationToolsCard = (
  h: MarketplaceDetailH,
  integration: PublicIntegration,
  model: MarketplaceDetailModel,
) => {
  const tools = integration.tools;
  const hasTools = tools.length > 0;

  return h.div
    .class(TOOLS_CARD)
    .attr("tabindex", "-1")
    .children(
      hasTools
        ? h.div
            .class(TOOLS_HEADER)
            .children(
              h.h2
                .class("text-lg font-normal")
                .children(`Available Tools (${integration.toolCount})`),
            )
        : null,
      h.div.class(TOOLS_BODY).children(
        hasTools
          ? h.div
              .class(TOOLS_SCROLL)
              .attr("data-orientation", "vertical")
              .style({ "--scroll-shadow-size": "40px" })
              .children(
                h.div
                  .class(TOOLS_GRID)
                  .children(
                    tools.map((tool) =>
                      ToolCardView(
                        h,
                        tool,
                        integration.name,
                        model.expandedTools.includes(tool.name),
                      ),
                    ),
                  ),
              )
          : h.div
              .class(TOOLS_EMPTY)
              .children(
                glyph(h, "PackageOpenIcon", 48, TOOLS_EMPTY_ICON),
                h.p
                  .class(TOOLS_EMPTY_COPY)
                  .children(
                    "This integration might not have tools available yet because no one has connected to it, or the tools haven't been synced. Try refreshing the page.",
                  ),
              ),
      ),
    );
};

/**
 * `WorkflowIcons`: a custom icon when the workflow has one, else its step
 * categories' icons, rotated and overlapped.
 */
const workflowIcons = (
  h: MarketplaceDetailH,
  workflow: RelatedWorkflow,
  iconSize = 25,
  maxIcons = 3,
) => {
  const categories = [...new Set(workflow.steps.map((step) => step.category))];
  const display = categories.slice(0, maxIcons);
  const custom =
    workflow.icon === undefined || workflow.icon === null
      ? null
      : workflowCustomIcon(
          h,
          workflow.icon,
          workflow.icon_color ?? null,
          iconSize,
        );

  if (custom !== null) {
    return h.div
      .class("flex min-h-8 items-center ")
      .children(
        h.div
          .class("relative flex min-w-8 items-center justify-center")
          .children(
            h.div
              .class("relative rounded-lg p-1")
              .children(
                h.div
                  .class("absolute inset-0 rounded-lg bg-zinc-700/60")
                  .style(
                    workflow.icon_color === undefined ||
                      workflow.icon_color === null
                      ? {}
                      : { backgroundColor: `${workflow.icon_color}26` },
                  ),
                h.div.class("relative").children(custom),
              ),
          ),
      );
  }

  return h.div.class("flex min-h-8 items-center -space-x-1.5 ").children(
    display.map((category, index) =>
      h.div
        .key(category)
        .class("relative flex min-w-8 items-center justify-center")
        .style({
          rotate:
            display.length > 1 ? (index % 2 === 0 ? "8deg" : "-8deg") : "0deg",
          zIndex: String(index),
        })
        .children(workflowStepIcon(h, category, iconSize)),
    ),
    categories.length > maxIcons
      ? h.div
          .class(
            "z-0 flex items-center justify-center rounded-lg bg-zinc-700/60 text-foreground-500",
          )
          .style({
            width: `${iconSize + 7}px`,
            height: `${iconSize + 7}px`,
            minWidth: `${iconSize + 7}px`,
            minHeight: `${iconSize + 7}px`,
            fontSize: `${Math.max(10, iconSize * 0.5)}px`,
          })
          .children(`+${categories.length - maxIcons}`)
      : null,
  );
};

/** The generated icon shapes are `path`/`circle`/`rect`/... elements. */
const shapeElement = <M>(h: H<M>, tag: string) => {
  switch (tag) {
    case "path":
      return h.path;
    case "circle":
      return h.circle;
    case "rect":
      return h.rect;
    case "ellipse":
      return h.ellipse;
    case "line":
      return h.line;
    case "polyline":
      return h.polyline;
    case "polygon":
      return h.polygon;
    default:
      return null;
  }
};

/** One vendored gaia-icons shape, its attributes as the component spreads them. */
const workflowIconShape = <M>(
  h: H<M>,
  slug: string,
  size: number,
  className?: string,
  color?: string | null,
): View.Content<M, never> | null => {
  const shape = WORKFLOW_ICON_SHAPES[slug];
  if (shape === undefined) return null;

  const base = h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size))
    .attr("height", String(size))
    .attr("viewBox", shape.viewBox)
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round");
  const styled =
    color === undefined || color === null ? base : base.style({ color });
  const svg = className === undefined ? styled : styled.class(className);

  return svg.children(
    shape.elements.map((element, index) => {
      const builder = shapeElement(h, element.tag);
      return builder === null
        ? null
        : builder
            .key(String(index))
            .attrs(element.attrs as Record<string, string>);
    }),
  ) as View.Content<M, never>;
};

/** `WorkflowIcons`' explicit icon branch: the user-chosen icon in its tile. */
const workflowCustomIcon = (
  h: MarketplaceDetailH,
  slug: string,
  color: string | null,
  size: number,
): View.Content<typeof MarketplaceDetailMessage.Type, never> | null =>
  workflowIconShape(h, slug, size, undefined, color);

/**
 * `WorkflowIcons`' step-category branch: `getToolCategoryIcon` with its
 * background tile, the logo for image tools and the vendored shape otherwise.
 */
const workflowStepIcon = (
  h: MarketplaceDetailH,
  category: string,
  size: number,
): View.Content<typeof MarketplaceDetailMessage.Type, never> | null => {
  const normalized = category.toLowerCase().replace(/\s+/g, "_");
  const key =
    WORKFLOW_ICON_ALIASES[normalized] ??
    WORKFLOW_ICON_ALIASES[category] ??
    normalized;
  const entry = WORKFLOW_TOOL_ICONS[key];
  if (entry === undefined) return null;

  const icon =
    entry.isImage && entry.logoPath !== null
      ? imageIcon(h, entry.logoPath, `${category} Icon`, size)
      : entry.isImage
        ? null
        : workflowIconShape(h, entry.icon, size, entry.iconColor);

  if (icon === null) return null;

  return h.div
    .class("relative rounded-lg p-1")
    .children(
      h.div.class(`absolute inset-0 rounded-lg ${entry.bgColor} `),
      h.div.class("relative").children(icon),
    );
};

const workflowCard = (h: MarketplaceDetailH, workflow: RelatedWorkflow) => {
  const creator = workflow.creator ?? null;
  const executions = workflow.total_executions ?? 0;
  const avatar = creator?.avatar ?? null;
  const creatorName = creator?.name?.trim() || "Unknown";
  // `isSystemCreator`: a workflow the product provisioned carries no byline.
  const showsByline = creator !== null && creator.id !== "system";

  const byline = showsByline
    ? h.div
        .class(WORKFLOW_CREATOR)
        .children(
          h.div
            .class(WORKFLOW_CREATOR_AVATAR)
            .children(
              avatar === null
                ? glyph(h, "UserCircle02Icon", 16, "h-4 w-4 text-zinc-400")
                : h.img
                    .attr("src", avatar)
                    .attr("alt", creatorName)
                    .attr("width", "100")
                    .attr("height", "100")
                    .class("object-contain"),
            ),
          h.span.class(WORKFLOW_CREATOR_NAME).children(creatorName),
        )
    : null;

  const runs =
    executions > 0
      ? h.div
          .class(WORKFLOW_EXECUTIONS)
          .children(
            glyph(h, "PlayIcon", 15, "w-4 text-zinc-500"),
            h.span.class("text-nowrap").children(formatRunCount(executions)),
          )
      : null;

  return h.div
    .key(workflow.id)
    .class(WORKFLOW_CARD)
    .children(
      h.a
        .attr("href", `/use-cases/${workflow.slug}`)
        .attr("aria-label", workflow.title)
        .class(WORKFLOW_LINK),
      h.div
        .class(WORKFLOW_TOP)
        .children(
          h.div.class(WORKFLOW_ICONS_ROW).children(workflowIcons(h, workflow)),
          h.div.class(WORKFLOW_RIGHT),
        ),
      h.div.children(
        h.div
          .class("flex items-center gap-2")
          .children(h.h3.class(WORKFLOW_TITLE).children(workflow.title)),
        h.div.class(WORKFLOW_DESCRIPTION).children(workflow.description),
      ),
      h.div
        .class(WORKFLOW_FOOTER)
        .children(
          h.div
            .class(WORKFLOW_FOOTER_ROW)
            .children(
              h.div.class(WORKFLOW_BYLINE).children(byline, runs),
              h.div
                .class(WORKFLOW_ACTIONS)
                .children(
                  h.span
                    .class("relative z-[2]")
                    .children(
                      h.button
                        .attr("type", "button")
                        .attr("tabindex", "0")
                        .attr("data-react-aria-pressable", "true")
                        .class(WORKFLOW_BUTTON)
                        .children("Create"),
                    ),
                ),
            ),
        ),
    );
};

/** `formatRunCount` from libs/shared/ts/src/utils/formatters.ts. */
const formatRunCount = (count: number): string => {
  if (count === 0) return "Never run";
  if (count === 1) return "Ran once";
  return `${formatCompactNumber(count)} runs`;
};

const formatCompactNumber = (count: number): string => {
  if (count < 1000) return String(count);
  if (count < 1_000_000) {
    const thousands = count / 1000;
    return `${thousands >= 100 ? Math.round(thousands) : Number(thousands.toFixed(1))}k`;
  }
  const millions = count / 1_000_000;
  return `${millions >= 100 ? Math.round(millions) : Number(millions.toFixed(1))}M`;
};

const viewMoreCard = (h: MarketplaceDetailH) =>
  h.a
    .attr("href", "/use-cases")
    .attr("aria-label", "View more workflows")
    .class(VIEW_MORE_CARD)
    .children(
      glyph(h, "CircleArrowUpRightIcon", 28, VIEW_MORE_ICON),
      h.span.class(VIEW_MORE_LABEL).children("View more"),
    );

const relatedWorkflows = (
  h: MarketplaceDetailH,
  workflows: readonly RelatedWorkflow[],
) => {
  if (workflows.length === 0) return null;

  return h.section.class(WORKFLOW_SECTION).children(
    h.div.children(
      h.h2.class(SECTION_TITLE).children("Workflows that use this integration"),
      h.p
        .class(SECTION_COPY)
        .children(
          "Featured and community workflows that automate this integration with GAIA. Clone any of them in one click.",
        ),
    ),
    h.div.class(WORKFLOW_GRID).children(
      workflows.map((workflow) => workflowCard(h, workflow)),
      viewMoreCard(h),
    ),
  );
};

const faqAccordion = (
  h: MarketplaceDetailH,
  faqs: readonly { readonly question: string; readonly answer: string }[],
  openQuestion: string | null,
) => {
  const rows: View.Content<typeof MarketplaceDetailMessage.Type, never>[] = [];

  faqs.forEach((faq, index) => {
    const isOpen = openQuestion === faq.question;
    const triggerId = `marketplace-faq-trigger-${index}`;
    const regionId = `marketplace-faq-region-${index}`;

    rows.push(
      h.div
        .key(faq.question)
        .attr("data-open", isOpen ? "true" : undefined)
        .attr("data-slot", "base")
        .attr("aria-label", faq.question)
        .children(
          h.h2
            .attr("data-open", isOpen ? "true" : undefined)
            .attr("data-slot", "heading")
            .children(
              h.button
                .attr("data-open", isOpen ? "true" : undefined)
                .attr("data-slot", "trigger")
                .attr("type", "button")
                .attr("tabindex", "0")
                .attr("data-react-aria-pressable", "true")
                .attr("id", triggerId)
                .attr("aria-expanded", isOpen ? "true" : "false")
                .attr("aria-controls", isOpen ? regionId : undefined)
                .class(ACCORDION_TRIGGER)
                .on(
                  "click",
                  MarketplaceDetailMessage.PressedFaq({
                    question: faq.question,
                  }),
                )
                .children(
                  h.div.class("flex-1 flex flex-col text-start").children(
                    h.span
                      .attr("data-open", isOpen ? "true" : undefined)
                      .attr("data-slot", "title")
                      .class(ACCORDION_TITLE)
                      .children(faq.question),
                  ),
                  h.span
                    .attr("aria-hidden", "true")
                    .attr("data-open", isOpen ? "true" : undefined)
                    .attr("data-slot", "indicator")
                    .class(ACCORDION_INDICATOR)
                    .children(AccordionChevron(h)),
                ),
            ),
          h.section.children(
            h.div
              .attr("hidden", isOpen ? undefined : "true")
              .attr("data-open", isOpen ? "true" : undefined)
              .attr("data-slot", "content")
              .attr("id", regionId)
              .attr("role", "region")
              .attr("aria-labelledby", triggerId)
              .class(ACCORDION_CONTENT)
              .children(faq.answer),
          ),
        ),
    );

    if (index < faqs.length - 1) {
      rows.push(
        h.hr
          .class(ACCORDION_DIVIDER)
          .attr("role", "separator")
          .attr("data-orientation", "horizontal"),
      );
    }
  });

  return h.div
    .class(ACCORDION)
    .attr("data-orientation", "vertical")
    .children(rows);
};

const integrationRichContent = (
  h: MarketplaceDetailH,
  integration: PublicIntegration,
  model: MarketplaceDetailModel,
  comparisonSlug: string | null,
  alternativeSlug: string | null,
) => {
  const howItWorks = integration.content?.howItWorks ?? [];
  const faqs = integration.content?.faqs ?? [];

  return h.div.class(RICH).children(
    howItWorks.length === 0
      ? null
      : h.section.class(SECTION).children(
          h.div.children(
            h.h2.class(SECTION_TITLE).children("How it works"),
            h.p
              .class(SECTION_COPY)
              .children(
                "Set up the automation in three simple steps, no code required.",
              ),
          ),
          h.ol.class(STEPS).children(
            howItWorks.map((step, index) =>
              h.li
                .key(step.title)
                .class(STEP)
                .children(
                  h.div
                    .class(STEP_NUMBER_WRAP)
                    .children(
                      h.span.class(STEP_NUMBER).children(String(index + 1)),
                    ),
                  h.div.children(
                    h.p.class(STEP_TITLE).children(step.title),
                    h.p.class(STEP_BODY).children(step.body),
                  ),
                ),
            ),
          ),
        ),
    faqs.length === 0
      ? null
      : h.section
          .class(FAQ_SECTION)
          .children(
            h.div.children(
              h.h2.class(SECTION_TITLE).children("Frequently asked questions"),
              h.p
                .class(SECTION_COPY)
                .children(
                  "Everything you need to know about connecting it to GAIA.",
                ),
            ),
            faqAccordion(h, faqs, model.openFaq),
          ),
    h.section.class(CTA_SECTION).children(
      h.h2
        .class(CTA_TITLE)
        .children("GAIA connects this integration with your entire stack"),
      h.p
        .class(CTA_COPY)
        .children(
          `This integration is just one piece of the puzzle. GAIA integrates with the rest of your tools across ${integration.category.toLowerCase()}, communication, productivity, and more, letting you build cross-tool automations in plain English without writing a single line of code.`,
        ),
      h.a
        .attr("href", "/marketplace")
        .attr("tabindex", "0")
        .attr("data-react-aria-pressable", "true")
        .class(CTA_BUTTON)
        .children(
          "Browse all integrations",
          detailGlyph(h, "ArrowRight02Icon", 24, "h-3.5 w-3.5"),
        ),
    ),
    comparisonSlug === null && alternativeSlug === null
      ? null
      : h.div
          .class(CROSS_LINKS)
          .children(
            comparisonSlug === null
              ? null
              : h.p.children(
                  "Evaluating your options? ",
                  h.a
                    .attr("href", `/compare/${comparisonSlug}`)
                    .class(CROSS_LINK)
                    .children(`Compare GAIA vs ${integration.name}`),
                ),
            alternativeSlug === null
              ? null
              : h.p.children(
                  "Looking to switch? ",
                  h.a
                    .attr("href", `/alternative-to/${alternativeSlug}`)
                    .class(CROSS_LINK)
                    .children(`Best ${integration.name} alternative guide`),
                ),
          ),
  );
};

/** `PublicIntegrationCard` at rest: the icon, title, copy, byline and stats. */
const relatedCard = (
  h: MarketplaceDetailH,
  integration: CommunityIntegration,
) => {
  const logo = integrationLogoPath(integration.integrationId);
  const iconUrl = integration.iconUrl;

  const icon =
    logo !== null
      ? imageIcon(h, logo, `${integration.integrationId} Icon`, 28)
      : iconUrl !== null && isRenderableIconSrc(iconUrl)
        ? imageIcon(h, iconUrl, "Integration icon", 28)
        : h.div
            .class(CARD_FALLBACK_ICON)
            .children(glyph(h, "PackageOpenIcon", 24));

  return h.a
    .key(integration.integrationId)
    .attr("href", `/marketplace/${integration.slug}`)
    .children(
      h.div.class(CARD).children(
        h.div
          .class(CARD_TOP)
          .children(
            h.div.class(CARD_ICON_TILE).children(icon),
            h.div
              .class(CARD_TEXT)
              .children(
                h.h3.class(CARD_TITLE).children(integration.name),
                h.span
                  .class(CARD_CATEGORY)
                  .children(categoryLabel(integration.category)),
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
};

const relatedIntegrations = (
  h: MarketplaceDetailH,
  currentSlug: string,
  category: string,
  integrations: readonly CommunityIntegration[],
) => {
  const shown = integrations
    .filter((integration) => integration.slug !== currentSlug)
    .slice(0, 6);

  if (shown.length === 0) return null;

  return h.section
    .class(WORKFLOW_SECTION)
    .children(
      h.div.children(
        h.h2.class(SECTION_TITLE).children("Related integrations"),
        h.p
          .class(SECTION_COPY)
          .children(
            `More ${categoryLabel(category)} integrations you can connect to GAIA.`,
          ),
      ),
      h.div
        .class(RELATED_GRID)
        .children(shown.map((integration) => relatedCard(h, integration))),
    );
};

const automateGuides = (
  h: MarketplaceDetailH,
  combos: readonly {
    readonly slug: string;
    readonly toolA: string;
    readonly toolB: string;
    readonly tagline: string;
  }[],
) => {
  if (combos.length === 0) return null;

  return h.section.class(WORKFLOW_SECTION).children(
    h.div.children(
      h.h2
        .class(SECTION_TITLE)
        .children("Automate this integration with other tools"),
      h.p
        .class(SECTION_COPY)
        .children(
          "Step-by-step guides for connecting it to the tools you already use.",
        ),
    ),
    h.div.class(RELATED_GRID).children(
      combos.map((combo) =>
        h.a
          .key(combo.slug)
          .attr("href", `/automate/${combo.slug}`)
          .class(COMBO_CARD)
          .children(
            h.h3.class(COMBO_TITLE).children(`${combo.toolA} + ${combo.toolB}`),
            h.p.class(COMBO_COPY).children(combo.tagline),
          ),
      ),
    ),
  );
};

const docsGuides = (
  h: MarketplaceDetailH,
  guides: readonly { readonly title: string; readonly url: string }[],
) => {
  if (guides.length === 0) return null;

  return h.section
    .class(DOCS_SECTION)
    .children(
      h.h2.class(DOCS_TITLE).children("Guides in the docs"),
      h.div
        .class(DOCS_GRID)
        .children(
          guides.map((guide) =>
            h.a
              .key(guide.url)
              .attr("href", guide.url)
              .class(DOCS_CARD)
              .children(
                h.h3.class(DOCS_CARD_TITLE).children(guide.title),
                h.p.class(DOCS_CARD_COPY).children("docs.heygaia.io"),
              ),
          ),
        ),
    );
};

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const MarketplaceDetailPageDef = Html.component({
  name: "MarketingMarketplaceDetailPage",
  props: MarketplaceDetailProps,
  model: MarketplaceDetailModel,
  message: MarketplaceDetailMessage,
});

export const MarketplaceDetailPageNoDeps = MarketplaceDetailPageDef.make({
  init: ($) => ({
    openFaq: $.props.integration.content?.faqs?.[0]?.question ?? null,
    expandedTools: [],
    copied: false,
  }),

  update: {
    PressedFaq: ($, { question }) =>
      $.evolve({
        openFaq: $.model.openFaq === question ? null : question,
      }),
    ToggledTool: ($, { name }) =>
      $.evolve({
        expandedTools: $.model.expandedTools.includes(name)
          ? $.model.expandedTools.filter((entry) => entry !== name)
          : [...$.model.expandedTools, name],
      }),
    PressedShare: ($) =>
      $.evolve({ copied: true }).run(
        CopyShareLink.make({ url: $.props.shareUrl }),
      ),
    CopiedLink: ($) => $.evolve({ copied: true }),
    CopyFailed: ($) => $.evolve({ copied: false }),
  },

  view: (h, model) => {
    const integration = h.props.integration;
    const isNative = integration.source === "platform";

    return h.div.class(PAGE).children(
      h.div.class(VIEWPORT).children(
        h.div.class(CONTAINER).children(
          heroBreadcrumbs(
            h,
            [
              { label: "Home", href: "/" },
              { label: "Marketplace", href: "/marketplace" },
              {
                label:
                  integration.category.charAt(0).toUpperCase() +
                  integration.category.slice(1),
              },
            ],
            "mb-3",
          ),
          integrationHeader(h, integration, model.copied),
          integrationMetaBar(h, integration, isNative),
          integrationUseCases(h, integration),
          integrationToolsCard(h, integration, model),
          relatedWorkflows(h, h.props.relatedWorkflows),
          integrationRichContent(
            h,
            integration,
            model,
            h.props.comparisonSlug ?? null,
            h.props.alternativeSlug ?? null,
          ),
          relatedIntegrations(
            h,
            integration.slug,
            integration.category,
            h.props.relatedIntegrations,
          ),
          automateGuides(h, h.props.automateCombos),
          docsGuides(h, h.props.docsGuides),
        ),
      ),
    );
  },
});

export const MarketplaceDetailPage = MarketplaceDetailPageNoDeps.pipe(
  Component.provide([CopyShareLink.layer]),
);
