import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";

/**
 * `/alternative-to`, ported 1:1 from
 * apps/web/src/app/[locale]/(landing)/alternative-to/page.tsx and its local
 * `AlternativeCard`.
 *
 * The route groups the translated alternatives by category in the hub's
 * display order and hands the finished sections over as props, so both
 * branches render the same catalogue without the page knowing the category
 * keys. The closing CTA and its `/compare` link are part of this port;
 * `FinalSection` stays React below it.
 *
 * `next/image` is replaced by plain `<img>` at the same `src`, `width` and
 * `height`; `next/link` by the `<a href>` it renders.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const AlternativeCardSchema = Schema.Struct({
  slug: Schema.String,
  name: Schema.String,
  tagline: Schema.String,
  domain: Schema.String,
  /** The competitor's GAIA fit, 0-5. */
  fitScore: Schema.Number,
});

const AlternativeSectionSchema = Schema.Struct({
  label: Schema.String,
  alternatives: Schema.Array(AlternativeCardSchema),
});

const AlternativesPageProps = Schema.Struct({
  heading: Schema.String,
  subtitle: Schema.String,
  /** `t("fit_score")`, read by each card's pip row. */
  fitLabel: Schema.String,
  sections: Schema.Array(AlternativeSectionSchema),
  cta: Schema.Struct({
    title: Schema.String,
    description: Schema.String,
    linkLabel: Schema.String,
  }),
});

export type AlternativeCard = typeof AlternativeCardSchema.Type;
export type AlternativeSection = typeof AlternativeSectionSchema.Type;
export type AlternativesPageProps = typeof AlternativesPageProps.Type;

const AlternativesModel = Schema.Struct({});

export type AlternativesModel = typeof AlternativesModel.Type;

/** The hub has no controls; the branch exists so `update` stays total. */
export const AlternativesMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
});

type AlternativesH = H<typeof AlternativesMessage.Type>;

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

const CARD =
  "group flex flex-col gap-3 rounded-3xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50";
const CARD_ICONS = "flex items-center -space-x-2";
const GAIA_TILE = "relative flex h-9 w-9 items-center justify-center p-0";
const FAVICON_TILE =
  "relative flex h-8 w-8 items-center justify-center overflow-hidden rounded-md p-0";
const CARD_TITLE =
  "text-lg font-medium text-white transition-colors group-hover:text-primary";
const CARD_TAGLINE = "text-sm text-zinc-500";
const FIT_ROW = "mt-auto flex items-center gap-1.5 pt-2";
const FIT_PIP = "inline-block h-2 w-2 rounded-full";
const FIT_SCORE = "ml-1 text-xs text-zinc-500";

const CTA_SECTION = "mt-20 rounded-3xl bg-zinc-800 p-8 text-center";
const CTA_LINK =
  "inline-flex items-center gap-2 rounded-full bg-primary px-6 py-3 text-sm font-medium text-black transition-opacity hover:opacity-90";

const GAIA_LOGO = "/images/logos/macos.webp";

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const AlternativeCardView = (
  h: AlternativesH,
  alt: AlternativeCard,
  fitLabel: string,
) =>
  h.a
    .attr("href", `/alternative-to/${alt.slug}`)
    .class(CARD)
    .key(alt.slug)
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
                `https://www.google.com/s2/favicons?domain=${alt.domain}&sz=128`,
              )
              .attr("alt", alt.name)
              .attr("width", "40")
              .attr("height", "40"),
          ),
      ),
      h.h3.class(CARD_TITLE).children(alt.name),
      h.p.class(CARD_TAGLINE).children(alt.tagline),
      h.div
        .class(FIT_ROW)
        .attr("role", "img")
        .attr("aria-label", `${fitLabel}: ${alt.fitScore}/5`)
        .children(
          [0, 1, 2, 3, 4].map((index) =>
            h.span
              .key(`pip-${index}`)
              .class(
                `${FIT_PIP} ${index < alt.fitScore ? "bg-emerald-400" : "bg-zinc-700"}`,
              ),
          ),
          h.span.class(FIT_SCORE).children(`${alt.fitScore}/5`),
        ),
    );

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const AlternativesPageDef = Html.component({
  name: "MarketingAlternativesPage",
  props: AlternativesPageProps,
  model: AlternativesModel,
  message: AlternativesMessage,
});

export const AlternativesPageNoDeps = AlternativesPageDef.make({
  init: () => ({}),

  update: {
    NothingChanged: ($) => $.model,
  },

  view: (h) =>
    h.div
      .class("mx-auto max-w-5xl px-6 pt-36 pb-24")
      .children(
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
        h.div
          .class("space-y-16")
          .children(
            h.props.sections.map((section) =>
              h.section
                .key(section.label)
                .children(
                  h.h2
                    .class("mb-6 text-2xl font-semibold text-white")
                    .children(section.label),
                  h.div
                    .class("grid gap-6 md:grid-cols-2 lg:grid-cols-3")
                    .children(
                      section.alternatives.map((alt) =>
                        AlternativeCardView(h, alt, h.props.fitLabel),
                      ),
                    ),
                ),
            ),
          ),
        h.section
          .class(CTA_SECTION)
          .children(
            h.h2
              .class("mb-3 text-2xl font-semibold text-white")
              .children(h.props.cta.title),
            h.p
              .class("mx-auto mb-6 max-w-lg text-zinc-400")
              .children(h.props.cta.description),
            h.a
              .attr("href", "/compare")
              .class(CTA_LINK)
              .children(h.props.cta.linkLabel),
          ),
      ),
});

/** Nothing to provide: the page reads its content from props. */
export const AlternativesPage = AlternativesPageNoDeps;
