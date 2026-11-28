import { UiSchema, type View } from "@effect/ui";
import { Html } from "@effect/ui/html";
import { Schema } from "effect";
import {
  buttonLink,
  hubComboCard,
  hubPagination,
} from "./learnAutomateSections";

/**
 * `/automate` and its later pages, ported 1:1 from
 * apps/web/src/app/[locale]/(landing)/automate/Hub.tsx (plus
 * `components/seo/HubPagination`).
 *
 * The route pages the translated combos in the order the hub has always shown
 * them (grouped by the first letter of `toolA`, letters sorted) and hands over
 * the letter jump nav, the current page's letter groups and the CTA copy, so
 * the two branches read one snapshot. `JsonLd` and `FinalSection` stay React
 * around the page.
 *
 * The card's favicon tiles follow `ToolFavicon`, which is not the same map as
 * `comboApps`': an app with no entry there renders no tile at all, exactly as
 * React does.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const HubComboSchema = Schema.Struct({
  slug: Schema.String,
  toolA: Schema.String,
  toolASlug: Schema.String,
  toolB: Schema.String,
  toolBSlug: Schema.String,
  tagline: Schema.String,
});

const AutomatePageProps = Schema.Struct({
  heading: Schema.String,
  subtitle: Schema.String,
  /** `combos_count` with the catalogue's size interpolated. */
  countLabel: Schema.String,
  /** The letter jump nav, in the catalogue's letter order. */
  letters: Schema.Array(
    Schema.Struct({ letter: Schema.String, href: Schema.String }),
  ),
  /** The current page's letters, each with the combos it holds on this page. */
  groups: Schema.Array(
    Schema.Struct({
      letter: Schema.String,
      combos: Schema.Array(HubComboSchema),
    }),
  ),
  page: Schema.Number,
  totalPages: Schema.Number,
  cta: Schema.Struct({
    heading: Schema.String,
    description: Schema.String,
    label: Schema.String,
    href: Schema.String,
  }),
  /** Locale prefix for the combo and pager hrefs. */
  hrefPrefix: Schema.optional(Schema.String),
});

export type AutomateProps = typeof AutomatePageProps.Type;

const AutomateModel = Schema.Struct({});

export type AutomateModel = typeof AutomateModel.Type;

/** The hub has no controls; the branch exists so `update` stays total. */
export const AutomateMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
});

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

const PAGE = "mx-auto max-w-5xl px-6 pt-36 pb-24";
const HEADER = "mb-16 text-center";
const HEADING = "mb-4 font-serif text-5xl font-normal text-white md:text-6xl";
const SUBTITLE = "mx-auto max-w-2xl text-xl text-zinc-400";
const COUNT = "mt-3 text-sm text-zinc-500";

const LETTER_NAV = "mb-12 flex flex-wrap gap-2";
const LETTER_LINK =
  "flex h-8 w-8 items-center justify-center rounded-lg bg-zinc-800 text-sm font-medium text-zinc-400 transition hover:bg-zinc-700 hover:text-white";

const GROUP = "mb-12";
const GROUP_HEADING =
  "mb-4 border-b border-zinc-700 pb-2 text-xl font-semibold text-zinc-300";
const GRID = "grid gap-4 sm:grid-cols-2 lg:grid-cols-3";

const CTA = "mt-8 rounded-3xl bg-zinc-800 p-8 text-center";
const CTA_HEADING = "mb-3 text-2xl font-semibold text-white";
const CTA_COPY = "mb-6 text-zinc-400";

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const AutomatePageDef = Html.component({
  name: "MarketingAutomatePage",
  props: AutomatePageProps,
  model: AutomateModel,
  message: AutomateMessage,
});

export const AutomatePageNoDeps = AutomatePageDef.make({
  init: () => ({}),

  update: {
    NothingChanged: ($) => $.model,
  },

  view: (h) => {
    const groups: View.Content<typeof AutomateMessage.Type, never>[] =
      h.props.groups.map((group) =>
        h.div
          .key(group.letter)
          .attr("id", `letter-${group.letter}`)
          .class(GROUP)
          .children(
            h.h2.class(GROUP_HEADING).children(group.letter),
            h.div
              .class(GRID)
              .children(
                group.combos.map((combo) =>
                  hubComboCard(h, combo, h.props.hrefPrefix ?? ""),
                ),
              ),
          ),
      );

    return h.div.class(PAGE).children(
      h.header
        .class(HEADER)
        .children(
          h.h1.class(HEADING).children(h.props.heading),
          h.p.class(SUBTITLE).children(h.props.subtitle),
          h.p.class(COUNT).children(h.props.countLabel),
        ),

      h.div
        .class(LETTER_NAV)
        .children(
          h.props.letters.map((letter) =>
            h.a
              .key(letter.letter)
              .attr("href", letter.href)
              .class(LETTER_LINK)
              .children(letter.letter),
          ),
        ),

      groups,

      hubPagination(
        h,
        `${h.props.hrefPrefix ?? ""}/automate`,
        h.props.page,
        h.props.totalPages,
      ),

      h.div
        .class(CTA)
        .children(
          h.h2.class(CTA_HEADING).children(h.props.cta.heading),
          h.p.class(CTA_COPY).children(h.props.cta.description),
          buttonLink(h, h.props.cta.href, h.props.cta.label, "medium"),
        ),
    );
  },
});

/** Nothing to provide: the page reads its groups from props. */
export const AutomatePage = AutomatePageNoDeps;
