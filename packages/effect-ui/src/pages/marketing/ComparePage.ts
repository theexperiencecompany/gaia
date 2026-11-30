import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";

/**
 * `/compare`, ported 1:1 from
 * apps/web/src/app/[locale]/(landing)/compare/Hub.tsx and the shared
 * HubPagination.
 *
 * The route hands over the translated strings and the comparison cards already
 * grouped in the hub's category order, so the two branches read one snapshot
 * and the page keeps no data logic of its own. Pagination is reproduced with
 * plain anchors: page 1 is the hub itself, later pages are `/compare/page/N`.
 *
 * `next/image` is replaced by plain `<img>` at the same `src`, `width` and
 * `height`; `next/link` by the `<a href>` it renders. Neither changes the
 * layout box.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

export const ComparisonCardSchema = Schema.Struct({
  slug: Schema.String,
  /** The competitor's display name, used for the favicon's alt text. */
  name: Schema.String,
  /** `t("gaia_vs", { name })`, resolved by the route. */
  title: Schema.String,
  tagline: Schema.String,
  description: Schema.String,
  domain: Schema.String,
});

const ComparisonGroupSchema = Schema.Struct({
  category: Schema.String,
  comparisons: Schema.Array(ComparisonCardSchema),
});

const ComparePageProps = Schema.Struct({
  heading: Schema.String,
  subtitle: Schema.String,
  groups: Schema.Array(ComparisonGroupSchema),
  page: Schema.Number,
  totalPages: Schema.Number,
});

export type ComparisonCard = typeof ComparisonCardSchema.Type;
export type ComparisonGroup = typeof ComparisonGroupSchema.Type;
export type ComparePageProps = typeof ComparePageProps.Type;

const CompareModel = Schema.Struct({});

export type CompareModel = typeof CompareModel.Type;

/** The hub has no controls; the branch exists so `update` stays total. */
export const CompareMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
});

type CompareH = H<typeof CompareMessage.Type>;

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

const PAGE_LINK =
  "flex h-8 min-w-8 items-center justify-center rounded-lg bg-zinc-800 px-2 text-sm font-medium text-zinc-400 transition hover:bg-zinc-700 hover:text-white";
const CURRENT_PAGE =
  "flex h-8 min-w-8 items-center justify-center rounded-lg bg-zinc-700 px-2 text-sm font-medium text-white";

const CARD =
  "group flex flex-col gap-3 rounded-3xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50";
const CARD_ICONS = "flex items-center -space-x-2";
const GAIA_TILE = "relative flex h-9 w-9 items-center justify-center p-0";
const FAVICON_TILE =
  "relative flex h-8 w-8 items-center justify-center rounded-md overflow-hidden p-0";
const CARD_TITLE =
  "text-lg font-medium text-white transition-colors group-hover:text-primary";
const CARD_TAGLINE = "text-sm text-zinc-500";
const CARD_DESCRIPTION = "line-clamp-2 text-sm leading-relaxed text-zinc-400";

const GAIA_LOGO = "/images/logos/macos.webp";

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const ComparisonCardView = <Msg>(h: H<Msg>, comparison: ComparisonCard) =>
  h.a
    .attr("href", `/compare/${comparison.slug}`)
    .class(CARD)
    .key(comparison.slug)
    .children(
      h.div.class(CARD_ICONS).children(
        h.div
          .class(GAIA_TILE)
          .style({ rotate: "-9deg", zIndex: "1" })
          .children(
            h.img
              .attr("src", GAIA_LOGO)
              .attr("alt", "GAIA")
              .attr("width", "50")
              .attr("height", "50"),
          ),
        h.div
          .class(FAVICON_TILE)
          .style({ rotate: "9deg", zIndex: "0" })
          .children(
            h.img
              .attr(
                "src",
                `https://www.google.com/s2/favicons?domain=${comparison.domain}&sz=128`,
              )
              .attr("alt", comparison.name)
              .attr("width", "40")
              .attr("height", "40"),
          ),
      ),
      h.h3.class(CARD_TITLE).children(comparison.title),
      h.p.class(CARD_TAGLINE).children(comparison.tagline),
      h.p.class(CARD_DESCRIPTION).children(comparison.description),
    );

/**
 * `ComparisonCardGrid`, shared by the hub, its later pages and a category page.
 * The grid is the same box in all three React call sites.
 */
export const ComparisonGrid = <Msg>(
  h: H<Msg>,
  comparisons: readonly ComparisonCard[],
) =>
  h.div
    .class("grid gap-6 md:grid-cols-2 lg:grid-cols-3")
    .children(
      comparisons.map((comparison) => ComparisonCardView(h, comparison)),
    );

const Pagination = (h: CompareH, page: number, totalPages: number) => {
  if (totalPages <= 1) return null;

  const pageHref = (target: number) =>
    target <= 1 ? "/compare" : `/compare/page/${target}`;
  const pageLink = (target: number, label: string, rel?: string) => {
    const link = h.a
      .key(`${rel ?? "page"}-${target}`)
      .attr("href", pageHref(target))
      .attr(
        "aria-label",
        rel === "prev" ? "\u2190 Previous page" : "Next page \u2192",
      )
      .class(PAGE_LINK);
    return (rel === undefined ? link : link.attr("rel", rel)).children(label);
  };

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
                .attr("href", pageHref(pageNumber))
                .class(PAGE_LINK)
                .children(String(pageNumber)),
      ),
      page < totalPages ? pageLink(page + 1, "\u2192", "next") : null,
    );
};

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const ComparePageDef = Html.component({
  name: "MarketingComparePage",
  props: ComparePageProps,
  model: CompareModel,
  message: CompareMessage,
});

export const ComparePageNoDeps = ComparePageDef.make({
  init: () => ({}),

  update: {
    NothingChanged: ($) => $.model,
  },

  view: (h) =>
    h.div.class("mx-auto max-w-5xl px-6 pt-36 pb-24").children(
      h.header
        .class("mb-16 text-center")
        .children(
          h.h1
            .class(
              "mb-4 font-serif text-5xl font-normal text-white md:text-6xl",
            )
            .children(h.props.heading),
          h.p
            .class("mx-auto max-w-2xl text-xl text-zinc-400")
            .children(h.props.subtitle),
        ),
      h.props.groups.map((group) =>
        h.div
          .key(group.category)
          .class("mb-14")
          .children(
            h.h2
              .class(
                "mb-6 border-b border-zinc-700 pb-3 text-xl font-semibold text-zinc-300",
              )
              .children(group.category),
            ComparisonGrid(h, group.comparisons),
          ),
      ),
      Pagination(h, h.props.page, h.props.totalPages),
    ),
});

/** Nothing to provide: the page reads its content from props. */
export const ComparePage = ComparePageNoDeps;
