import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import {
  integrationLogoPath,
  isRenderableIconSrc,
  MARKETPLACE_GLYPHS,
} from "./marketplaceIcons";

/**
 * The widgets `/learn` and `/automate` share, ported 1:1 from the React pieces
 * they replace:
 *
 * - `hubPagination` — `components/seo/HubPagination` (the numbered pager the
 *   two hubs and their `/page/[page]` siblings render).
 * - `termCard`, `hubComboCard`, `relatedComboCard`, `relatedAutomations` —
 *   `GlossaryTermGrid`, the automate hub's card and
 *   `components/seo/RelatedAutomationsGrid` + `HubGroupSection`.
 * - `docsGuides`, `linkCardGrid`, `linkCardSection`, `buttonLink` —
 *   `DocsGuidesSection`, the related-link cards the templates render by hand
 *   and the HeroUI `Button as="a"` CTAs.
 * - `comboAppIcon` / `comboAppIcons` — `ComboAppIcon` over `IntegrationIcon`,
 *   i.e. `getToolCategoryIcon`'s image branch, plus the site favicon it falls
 *   back to for apps the icon catalogue does not carry.
 *
 * `next/image` is replaced by plain `<img>` at the same `src`, `width`,
 * `height` and classes (`AutoInvertIcon`'s 3x raster box included);
 * `next/link` by the `<a href>` it renders.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

/** A `/learn/[term]` page as a hub card lists it. */
export const TermSchema = Schema.Struct({
  slug: Schema.String,
  term: Schema.String,
  definition: Schema.String,
});

export type Term = typeof TermSchema.Type;

/** An app a combo pairs: the icon catalogue's file, or its site's favicon. */
export const AppSchema = Schema.Struct({
  slug: Schema.String,
  name: Schema.String,
});

export type App = typeof AppSchema.Type;

/** An `/automate/[combo]` page as a related-automations card lists it. */
export const ComboSchema = Schema.Struct({
  slug: Schema.String,
  title: Schema.String,
  tagline: Schema.String,
  /** The two apps, in the order the combo names them. */
  apps: Schema.Array(AppSchema),
});

export type Combo = typeof ComboSchema.Type;

export const DocsGuideSchema = Schema.Struct({
  title: Schema.String,
  url: Schema.String,
});

export type DocsGuide = typeof DocsGuideSchema.Type;

export const LinkCardSchema = Schema.Struct({
  href: Schema.String,
  title: Schema.String,
  description: Schema.String,
});

export type LinkCard = typeof LinkCardSchema.Type;

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

// `HubPagination`'s page link and current page, copied from the component.
const PAGE_LINK =
  "flex h-8 min-w-8 items-center justify-center rounded-lg bg-zinc-800 px-2 text-sm font-medium text-zinc-400 transition hover:bg-zinc-700 hover:text-white";
const CURRENT_PAGE =
  "flex h-8 min-w-8 items-center justify-center rounded-lg bg-zinc-700 px-2 text-sm font-medium text-white";

const CARD =
  "group rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50";

// `AutoInvertIcon`: every image is inset in an 18%-rounded square.
const ICON_IMG = "aspect-square rounded-[18%] object-contain";
const ICON_FALLBACK = "text-zinc-400";

// HeroUI `button({ color: "primary", variant: "solid", size: "md" })` for the
// call sites' radius. The two CTAs on /automate and /automate/[combo] are the
// only `Button as="a"` instances in these pages.
const BUTTON_PRIMARY =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-primary text-primary-foreground data-[hover=true]:opacity-hover";
const BUTTON_PRIMARY_FULL =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-4 min-w-20 h-10 text-small gap-2 rounded-full [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-primary text-primary-foreground data-[hover=true]:opacity-hover";

/** `ToolFavicon`'s own domain table from the automate hub (not `comboApps`'). */
export const TOOL_DOMAINS: Readonly<Record<string, string>> = {
  airtable: "airtable.com",
  asana: "asana.com",
  clickup: "clickup.com",
  discord: "discord.com",
  figma: "figma.com",
  github: "github.com",
  gmail: "gmail.com",
  "google-calendar": "calendar.google.com",
  "google-drive": "drive.google.com",
  hubspot: "hubspot.com",
  jira: "atlassian.com",
  linear: "linear.app",
  loom: "loom.com",
  "microsoft-teams": "teams.microsoft.com",
  notion: "notion.so",
  salesforce: "salesforce.com",
  slack: "slack.com",
  stripe: "stripe.com",
  teams: "teams.microsoft.com",
  todoist: "todoist.com",
  trello: "trello.com",
  zoom: "zoom.us",
};

// `appIconUrl` from features/integrations/lib/comboApps.ts.
const APP_DOMAINS: Readonly<Record<string, string>> = {
  airtable: "airtable.com",
  asana: "asana.com",
  clickup: "clickup.com",
  discord: "discord.com",
  figma: "figma.com",
  github: "github.com",
  gmail: "gmail.com",
  "google-calendar": "calendar.google.com",
  "google-docs": "docs.google.com",
  "google-drive": "drive.google.com",
  "google-sheets": "sheets.google.com",
  hubspot: "hubspot.com",
  jira: "atlassian.com",
  linear: "linear.app",
  loom: "loom.com",
  "microsoft-teams": "teams.microsoft.com",
  notion: "notion.so",
  salesforce: "salesforce.com",
  slack: "slack.com",
  stripe: "stripe.com",
  todoist: "todoist.com",
  trello: "trello.com",
  zoom: "zoom.us",
};

export const appIconUrl = (appSlug: string): string | undefined => {
  const domain = APP_DOMAINS[appSlug];
  return domain
    ? `https://www.google.com/s2/favicons?domain=${domain}&sz=128`
    : undefined;
};

// ---------------------------------------------------------------------------
// Icons
// ---------------------------------------------------------------------------

/**
 * `AutoInvertIcon` at rest: an SVG loads at its own size, a raster at 3x
 * constrained back to the requested box, as next/image does there.
 */
export const autoInvertIcon = <M>(
  h: H<M>,
  src: string,
  alt: string,
  size: number,
) =>
  src.toLowerCase().endsWith(".svg")
    ? h.img
        .attr("alt", alt)
        .attr("width", String(size))
        .attr("height", String(size))
        .attr("loading", "lazy")
        .attr("decoding", "async")
        .attr("src", src)
        .class(ICON_IMG)
    : h.img
        .attr("alt", alt)
        .attr("width", String(size * 3))
        .attr("height", String(size * 3))
        .attr("loading", "lazy")
        .attr("decoding", "async")
        .attr("src", src)
        .class(ICON_IMG)
        .style({ width: `${size}px`, height: `${size}px` });

/** `PackageOpenIcon`, `IntegrationIcon`'s fallback glyph for an unknown app. */
const packageOpenIcon = <M>(h: H<M>, size: number) => {
  const glyph = MARKETPLACE_GLYPHS.PackageOpenIcon;

  return h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size))
    .attr("height", String(size))
    .attr("viewBox", glyph.viewBox)
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .class(ICON_FALLBACK)
    .children(
      glyph.paths.map((d, index) =>
        h.path.key(String(index)).attr("d", d).attr("fill", "currentColor"),
      ),
    );
};

/**
 * `ComboAppIcon`: the configured logo when the icon catalogue has one, else
 * the app's favicon (`iconUrl`), else the package-open fallback.
 */
export const comboAppIcon = <M>(h: H<M>, app: App, size = 28) => {
  const logo = integrationLogoPath(app.slug);
  if (logo !== null) return autoInvertIcon(h, logo, `${app.slug} Icon`, size);

  const favicon = appIconUrl(app.slug);
  if (favicon !== undefined && isRenderableIconSrc(favicon)) {
    return autoInvertIcon(h, favicon, `${app.slug} Icon`, size);
  }

  return packageOpenIcon(h, size);
};

/** `ComboAppIcons`: the pair, tilted apart and overlapping. */
export const comboAppIcons = <M>(h: H<M>, apps: readonly App[]) =>
  h.span.class("flex shrink-0 items-center -space-x-2").children(
    apps.map((app, index) =>
      h.span
        .key(app.slug)
        .class("relative flex items-center justify-center")
        .style({
          rotate: `${index === 0 ? -9 : 9}deg`,
          zIndex: String(apps.length - index),
        })
        .children(comboAppIcon(h, app)),
    ),
  );

/** The automate hub's `ToolFavicon`: a bare favicon tile, nothing without a domain. */
const toolFavicon = <M>(
  h: H<M>,
  slug: string,
  name: string,
  rotate: string,
  zIndex: number,
) => {
  const domain = TOOL_DOMAINS[slug];
  if (!domain) return null;

  return h.div
    .class(
      "relative flex h-8 w-8 shrink-0 items-center justify-center overflow-hidden rounded-md",
    )
    .style({ rotate, zIndex: String(zIndex) })
    .children(
      h.img
        .attr(
          "src",
          `https://www.google.com/s2/favicons?domain=${domain}&sz=128`,
        )
        .attr("alt", name)
        .attr("width", "32")
        .attr("height", "32")
        .attr("loading", "lazy")
        .attr("decoding", "async"),
    );
};

// ---------------------------------------------------------------------------
// Cards
// ---------------------------------------------------------------------------

/** One `/learn/[term]` card: the term over its definition. */
export const termCard = <M>(h: H<M>, term: Term, hrefPrefix = "") =>
  h.a
    .key(term.slug)
    .attr("href", `${hrefPrefix}/learn/${term.slug}`)
    .class(
      "group flex flex-col gap-2 rounded-3xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50",
    )
    .children(
      h.h3
        .class(
          "mb-2 text-lg font-semibold text-white transition-colors group-hover:text-primary",
        )
        .children(term.term),
      h.p
        .class("line-clamp-3 text-sm leading-relaxed text-zinc-400")
        .children(term.definition),
    );

/** The term grid `GlossaryTermGrid` renders. */
export const termGrid = <M>(h: H<M>, terms: readonly Term[], hrefPrefix = "") =>
  h.div
    .class("grid gap-4 sm:grid-cols-2 lg:grid-cols-3")
    .children(terms.map((term) => termCard(h, term, hrefPrefix)));

/**
 * The related-concept card on `/learn/[term]`: the same link, at the smaller
 * two-column size with the title and definition classes that section uses.
 */
export const relatedTermCard = <M>(h: H<M>, term: Term, hrefPrefix = "") =>
  h.a
    .key(term.slug)
    .attr("href", `${hrefPrefix}/learn/${term.slug}`)
    .class(CARD)
    .children(
      h.h3
        .class(
          "mb-2 text-lg font-medium text-white transition-colors group-hover:text-primary",
        )
        .children(term.term),
      h.p
        .class("line-clamp-2 text-sm leading-relaxed text-zinc-400")
        .children(term.definition),
    );

/** The two-column related-concepts grid. */
export const relatedTermGrid = <M>(
  h: H<M>,
  terms: readonly Term[],
  hrefPrefix = "",
) =>
  h.div
    .class("grid gap-4 sm:grid-cols-2")
    .children(terms.map((term) => relatedTermCard(h, term, hrefPrefix)));

/** A card on the automate hub: bare tool favicons, then the pair and tagline. */
export const hubComboCard = <M>(
  h: H<M>,
  combo: {
    readonly slug: string;
    readonly toolA: string;
    readonly toolASlug: string;
    readonly toolB: string;
    readonly toolBSlug: string;
    readonly tagline: string;
  },
  hrefPrefix = "",
) =>
  h.a
    .key(combo.slug)
    .attr("href", `${hrefPrefix}/automate/${combo.slug}`)
    .class(
      "group flex flex-col gap-3 rounded-3xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50",
    )
    .children(
      h.div
        .class("flex items-center -space-x-2")
        .children(
          toolFavicon(h, combo.toolASlug, combo.toolA, "-9deg", 1),
          toolFavicon(h, combo.toolBSlug, combo.toolB, "9deg", 0),
        ),
      h.h3
        .class(
          "text-base font-medium text-white transition-colors group-hover:text-primary",
        )
        .children(`${combo.toolA} + ${combo.toolB}`),
      h.p
        .class("line-clamp-2 text-sm leading-relaxed text-zinc-500")
        .children(combo.tagline),
    );

/** `RelatedAutomationsGrid`'s card: the tilted logo pair beside the title. */
export const relatedComboCard = <M>(h: H<M>, combo: Combo, hrefPrefix = "") =>
  h.a
    .key(combo.slug)
    .attr("href", `${hrefPrefix}/automate/${combo.slug}`)
    .class(
      "group flex flex-col gap-2 rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50",
    )
    .children(
      h.span
        .class("flex items-center gap-3")
        .children(
          comboAppIcons(h, combo.apps),
          h.h3
            .class("text-base font-medium text-white group-hover:text-primary")
            .children(combo.title),
        ),
      h.p.class("line-clamp-2 text-xs text-zinc-400").children(combo.tagline),
    );

// ---------------------------------------------------------------------------
// Sections
// ---------------------------------------------------------------------------

/** `HubPagination`: every page a crawlable `<a>`, the current one a `<span>`. */
export const hubPagination = <M>(
  h: H<M>,
  pathname: string,
  page: number,
  totalPages: number,
): View.Content<M, never> | null => {
  if (totalPages <= 1) return null;

  const href = (target: number) =>
    target <= 1 ? pathname : `${pathname}/page/${target}`;
  const pageLink = (target: number, label: string, rel: "prev" | "next") =>
    h.a
      .key(`${rel}-${target}`)
      .attr("href", href(target))
      .attr("rel", rel)
      .attr(
        "aria-label",
        rel === "prev" ? "\u2190 Previous page" : "Next page \u2192",
      )
      .class(PAGE_LINK)
      .children(label);

  return h.nav
    .attr("aria-label", "Pagination")
    .class("mt-4 flex flex-wrap items-center justify-center gap-2")
    .children(
      page > 1 ? pageLink(page - 1, "\u2190", "prev") : null,
      Array.from({ length: totalPages }, (_, index) => index + 1).map(
        (pageNumber) =>
          pageNumber === page
            ? h.span
                .key(String(pageNumber))
                .attr("aria-current", "page")
                .class(CURRENT_PAGE)
                .children(String(pageNumber))
            : h.a
                .key(String(pageNumber))
                .attr("href", href(pageNumber))
                .class(PAGE_LINK)
                .children(String(pageNumber)),
      ),
      page < totalPages ? pageLink(page + 1, "\u2192", "next") : null,
    );
};

/**
 * `DocsGuidesSection`: nothing when the slug has no mapped guides, else the
 * two-column cards under the heading class its call site passes.
 */
export const docsGuides = <M>(
  h: H<M>,
  heading: string,
  guides: readonly DocsGuide[],
  headingClass = "mb-6 text-3xl font-semibold text-white",
): View.Content<M, never> | null =>
  guides.length === 0
    ? null
    : h.section
        .class("mb-16")
        .children(
          h.h2.class(headingClass).children(heading),
          h.div
            .class("grid gap-4 sm:grid-cols-2")
            .children(
              guides.map((guide) =>
                h.a
                  .key(guide.url)
                  .attr("href", guide.url)
                  .class(CARD)
                  .children(
                    h.h3
                      .class(
                        "mb-2 text-lg font-medium text-white transition-colors group-hover:text-primary",
                      )
                      .children(guide.title),
                    h.p
                      .class("text-sm leading-relaxed text-zinc-400")
                      .children("docs.heygaia.io"),
                  ),
              ),
            ),
        );

/** A related-links grid; `columns` is the call site's `sm:grid-cols-*`. */
export const linkCardGrid = <M>(
  h: H<M>,
  items: readonly LinkCard[],
  columns: 2 | 3,
  titleClass: string,
  descriptionClass: string,
) =>
  h.div
    .class(
      columns === 2 ? "grid gap-4 sm:grid-cols-2" : "grid gap-4 sm:grid-cols-3",
    )
    .children(
      items.map((item) =>
        h.a
          .key(item.href)
          .attr("href", item.href)
          .class(CARD)
          .children(
            h.h3.class(titleClass).children(item.title),
            h.p.class(descriptionClass).children(item.description),
          ),
      ),
    );

/** A titled section of related-link cards, as the templates render them. */
export const linkCardSection = <M>(
  h: H<M>,
  heading: string,
  headingClass: string,
  items: readonly LinkCard[],
  columns: 2 | 3,
  titleClass: string,
  descriptionClass: string,
): View.Content<M, never> =>
  h.section
    .class("mb-16")
    .children(
      h.h2.class(headingClass).children(heading),
      linkCardGrid(h, items, columns, titleClass, descriptionClass),
    );

/**
 * `RelatedAutomationsGrid` inside its `HubGroupSection`: a heading (whose
 * children may carry an inline app icon) and the optional link to the app's
 * whole list.
 */
export const relatedAutomations = <M>(
  h: H<M>,
  heading: View.Children<M, never>,
  headingClass: string,
  combos: readonly Combo[],
  allLink: { readonly href: string; readonly label: string } | null,
  hrefPrefix = "",
): View.Content<M, never> | null =>
  combos.length === 0
    ? null
    : h.section
        .class("mb-16")
        .children(
          h.div
            .class(
              "mb-6 flex flex-wrap items-baseline justify-between gap-x-6 gap-y-2",
            )
            .children(
              h.h2.class(headingClass).children(heading),
              allLink === null
                ? null
                : h.a
                    .attr("href", allLink.href)
                    .class("text-sm text-zinc-400 hover:text-white")
                    .children(allLink.label),
            ),
          h.div
            .class("grid gap-4 sm:grid-cols-3")
            .children(
              combos.map((combo) => relatedComboCard(h, combo, hrefPrefix)),
            ),
        );

/** HeroUI `Button as="a" color="primary"` at rest: the anchor it renders. */
export const buttonLink = <M>(
  h: H<M>,
  href: string,
  label: string,
  radius: "medium" | "full",
) =>
  h.a
    .attr("href", href)
    .attr("role", "button")
    .attr("tabindex", "0")
    .attr("data-react-aria-pressable", "true")
    .class(radius === "full" ? BUTTON_PRIMARY_FULL : BUTTON_PRIMARY)
    .children(label);
