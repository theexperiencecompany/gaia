import { UiSchema, type View } from "@effect/ui";
import { Html } from "@effect/ui/html";
import { Schema } from "effect";
import { Breadcrumbs, CrumbSchema } from "./detailSections";
import {
  hubPagination,
  TermSchema,
  termCard,
  termGrid,
} from "./learnAutomateSections";

/**
 * `/learn` and its later pages, ported 1:1 from
 * apps/web/src/app/[locale]/(landing)/learn/Hub.tsx (plus
 * `components/seo/HubPagination`), and `/learn/category/[category]`, ported
 * from that route over `components/seo/CategoryHubPage` and
 * `GlossaryTermGrid`.
 *
 * Both routes are server-loaded: the route pages the glossary in the hub's
 * category order (or resolves one category) and hands over the translated
 * headings, category labels and the current page's terms, so the two branches
 * read one snapshot. `JsonLd` and `FinalSection` stay React around the branch.
 *
 * The page keeps the hub's grouping logic because it is pure: terms are listed
 * under their category in the order the route passes, and an empty category
 * renders nothing.
 *
 * `next/link` is replaced by the `<a href>` it renders; the route passes the
 * localized hrefs.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const LearnTermSchema = Schema.Struct({
  slug: Schema.String,
  term: Schema.String,
  definition: Schema.String,
  category: Schema.String,
});

const LearnPageProps = Schema.Struct({
  heading: Schema.String,
  subtitle: Schema.String,
  /** The hub's category order; `label` is the translated heading. */
  categories: Schema.Array(
    Schema.Struct({ key: Schema.String, label: Schema.String }),
  ),
  /** The current page's terms, in hub order. */
  terms: Schema.Array(LearnTermSchema),
  page: Schema.Number,
  totalPages: Schema.Number,
  /** Locale prefix for the card/pager hrefs (`""` on the default locale). */
  hrefPrefix: Schema.optional(Schema.String),
});

export type LearnProps = typeof LearnPageProps.Type;

const LearnModel = Schema.Struct({});

export type LearnModel = typeof LearnModel.Type;

/** Neither branch has a control; the branch exists so `update` stays total. */
export const LearnMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
});

const PAGE = "mx-auto max-w-5xl px-6 pt-36 pb-24";
const HEADER = "mb-16 text-center";
const HEADING = "mb-4 font-serif text-5xl font-normal text-white md:text-6xl";
const SUBTITLE = "mx-auto max-w-2xl text-xl text-zinc-400";
const SECTION = "mb-14";
const SECTION_HEADING = "mb-6 text-2xl font-semibold text-white";
const GRID = "grid gap-4 sm:grid-cols-2 lg:grid-cols-3";

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const LearnPageDef = Html.component({
  name: "MarketingLearnPage",
  props: LearnPageProps,
  model: LearnModel,
  message: LearnMessage,
});

export const LearnPageNoDeps = LearnPageDef.make({
  init: () => ({}),

  update: {
    NothingChanged: ($) => $.model,
  },

  view: (h) => {
    const sections: View.Content<typeof LearnMessage.Type, never>[] = [];
    for (const category of h.props.categories) {
      const terms = h.props.terms.filter(
        (term) => term.category === category.key,
      );
      if (terms.length === 0) continue;

      sections.push(
        h.section
          .key(category.key)
          .class(SECTION)
          .children(
            h.h2.class(SECTION_HEADING).children(category.label),
            h.div
              .class(GRID)
              .children(
                terms.map((term) =>
                  termCard(h, term, h.props.hrefPrefix ?? ""),
                ),
              ),
          ),
      );
    }

    return h.div
      .class(PAGE)
      .children(
        h.header
          .class(HEADER)
          .children(
            h.h1.class(HEADING).children(h.props.heading),
            h.p.class(SUBTITLE).children(h.props.subtitle),
          ),
        sections,
        hubPagination(
          h,
          `${h.props.hrefPrefix ?? ""}/learn`,
          h.props.page,
          h.props.totalPages,
        ),
      );
  },
});

/** Nothing to provide: the page reads its terms from props. */
export const LearnPage = LearnPageNoDeps;

// ---------------------------------------------------------------------------
// /learn/category/[category]
// ---------------------------------------------------------------------------

const LearnCategoryProps = Schema.Struct({
  breadcrumbs: Schema.Array(CrumbSchema),
  title: Schema.String,
  subtitle: Schema.String,
  terms: Schema.Array(TermSchema),
  /** Locale prefix for the card hrefs (`""` on the default locale). */
  hrefPrefix: Schema.optional(Schema.String),
});

export type LearnCategoryProps = typeof LearnCategoryProps.Type;

const LearnCategoryModel = Schema.Struct({});

export type LearnCategoryModel = typeof LearnCategoryModel.Type;

export const LearnCategoryMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
});

const CATEGORY_PAGE = "mx-auto max-w-5xl px-6 pt-36 pb-24";
const CATEGORY_HEADER = "mb-16";
const CATEGORY_SUBTITLE = "max-w-2xl text-xl text-zinc-400";

const LearnCategoryPageDef = Html.component({
  name: "MarketingLearnCategoryPage",
  props: LearnCategoryProps,
  model: LearnCategoryModel,
  message: LearnCategoryMessage,
});

export const LearnCategoryPageNoDeps = LearnCategoryPageDef.make({
  init: () => ({}),

  update: {
    NothingChanged: ($) => $.model,
  },

  view: (h) =>
    h.div
      .class(CATEGORY_PAGE)
      .children(
        Breadcrumbs(h, "mb-8", h.props.breadcrumbs),
        h.header
          .class(CATEGORY_HEADER)
          .children(
            h.h1.class(HEADING).children(h.props.title),
            h.p.class(CATEGORY_SUBTITLE).children(h.props.subtitle),
          ),
        h.h2.class("sr-only").children("Guides"),
        termGrid(h, h.props.terms, h.props.hrefPrefix ?? ""),
      ),
});

/** Nothing to provide: `CategoryHubPage`'s content arrives already resolved. */
export const LearnCategoryPage = LearnCategoryPageNoDeps;
