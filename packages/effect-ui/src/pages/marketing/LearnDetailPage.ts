import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import { Schema } from "effect";
import {
  Breadcrumbs,
  CrumbSchema,
  DocsGuideSchema,
  FaqAccordion,
  FaqItemSchema,
  Prose,
} from "./detailSections";
import {
  ComboSchema,
  docsGuides,
  LinkCardSchema,
  linkCardSection,
  relatedAutomations,
  relatedTermGrid,
  TermSchema,
} from "./learnAutomateSections";

/**
 * `/learn/[term]`, ported 1:1 from
 * apps/web/src/app/[locale]/(landing)/learn/[term]/page.tsx.
 *
 * The route resolves the translated term, its related terms/automations,
 * comparisons and docs guides server-side and hands every section over as
 * props, so this page keeps no data logic and both branches render one
 * snapshot. `JsonLd` and `FinalSection` stay React around the page.
 *
 * The FAQ accordion keeps the HeroUI Accordion's own single-selection state:
 * the first answer starts open and a second press closes it.
 *
 * `next/link` is replaced by the `<a href>` it renders; the route passes the
 * already-localized hrefs.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const LearnDetailProps = Schema.Struct({
  breadcrumbs: Schema.Array(CrumbSchema),
  term: Schema.String,
  definition: Schema.String,
  /** `"{understanding} {term}"`, resolved by the route. */
  understandingHeading: Schema.String,
  extendedDescription: Schema.String,
  /** `"{how_gaia_uses} {term}"`, resolved by the route. */
  gaiaHeading: Schema.String,
  howGaiaUsesIt: Schema.String,
  relatedHeading: Schema.String,
  relatedTerms: Schema.Array(TermSchema),
  faqHeading: Schema.String,
  faqs: Schema.Array(FaqItemSchema),
  /** `tools_that_use` with the term interpolated. */
  toolsHeading: Schema.String,
  tools: Schema.Array(LinkCardSchema),
  automationsHeading: Schema.String,
  automations: Schema.Array(ComboSchema),
  docsHeading: Schema.String,
  docs: Schema.Array(DocsGuideSchema),
  exploreHeading: Schema.String,
  explore: Schema.Array(LinkCardSchema),
  /** Locale prefix for the related-term/combo hrefs. */
  hrefPrefix: Schema.optional(Schema.String),
});

export type LearnDetailProps = typeof LearnDetailProps.Type;

const LearnDetailModel = Schema.Struct({
  openQuestion: Schema.NullOr(Schema.String),
});

export type LearnDetailModel = typeof LearnDetailModel.Type;

export const LearnDetailMessage = UiSchema.TaggedEnum({
  PressedQuestion: { question: Schema.String },
});

const FAQ_ID_PREFIX = "learn-detail-faq";

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

const BODY_SECTION = "mb-16";
const SECTION_HEADING = "mb-6 text-3xl font-semibold text-white";

const CARD_TITLE =
  "mb-2 text-lg font-medium text-white transition-colors group-hover:text-primary";
const CARD_DESCRIPTION = "text-sm leading-relaxed text-zinc-400";
const COMPARISON_TITLE =
  "mb-1 text-base font-medium text-white group-hover:text-primary";
const COMPARISON_DESCRIPTION = "text-xs text-zinc-400";

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const LearnDetailPageDef = Html.component({
  name: "MarketingLearnDetailPage",
  props: LearnDetailProps,
  model: LearnDetailModel,
  message: LearnDetailMessage,
});

export const LearnDetailPageNoDeps = LearnDetailPageDef.make({
  init: ($) => ({ openQuestion: $.props.faqs[0]?.question ?? null }),

  update: {
    PressedQuestion: ($, { question }) =>
      $.evolve({
        openQuestion: $.model.openQuestion === question ? null : question,
      }),
  },

  view: (h, model) =>
    h.article.class("mx-auto max-w-4xl px-6 pt-36 pb-24").children(
      Breadcrumbs(h, "mb-8", h.props.breadcrumbs),

      h.header
        .class("mb-16")
        .children(
          h.h1
            .class(
              "mb-6 font-serif text-5xl font-normal text-white md:text-6xl",
            )
            .children(h.props.term),
          h.div
            .class("rounded-3xl bg-zinc-800 p-8")
            .children(
              h.p
                .class("text-xl leading-relaxed text-zinc-200")
                .children(h.props.definition),
            ),
        ),

      h.section
        .class(BODY_SECTION)
        .children(
          h.h2
            .class("mb-4 text-3xl font-semibold text-white")
            .children(h.props.understandingHeading),
          Prose(
            h,
            h.props.extendedDescription,
            "text-lg leading-relaxed text-zinc-300",
          ),
        ),

      h.section
        .class("mb-16 rounded-3xl bg-zinc-800 p-8")
        .children(
          h.h2
            .class("mb-4 text-2xl font-semibold text-emerald-400")
            .children(h.props.gaiaHeading),
          Prose(
            h,
            h.props.howGaiaUsesIt,
            "text-lg leading-relaxed text-zinc-300",
          ),
        ),

      h.props.relatedTerms.length === 0
        ? null
        : h.section
            .class(BODY_SECTION)
            .children(
              h.h2.class(SECTION_HEADING).children(h.props.relatedHeading),
              relatedTermGrid(
                h,
                h.props.relatedTerms,
                h.props.hrefPrefix ?? "",
              ),
            ),

      h.section.class(BODY_SECTION).children(
        h.h2.class(SECTION_HEADING).children(h.props.faqHeading),
        FaqAccordion(
          h,
          h.props.faqs,
          model.openQuestion,
          (question) => LearnDetailMessage.PressedQuestion({ question }),
          FAQ_ID_PREFIX,
        ),
      ),

      h.props.tools.length === 0
        ? null
        : linkCardSection(
            h,
            h.props.toolsHeading,
            SECTION_HEADING,
            h.props.tools,
            3,
            COMPARISON_TITLE,
            COMPARISON_DESCRIPTION,
          ),

      relatedAutomations(
        h,
        [h.props.automationsHeading],
        SECTION_HEADING,
        h.props.automations,
        null,
        h.props.hrefPrefix ?? "",
      ),

      docsGuides(h, h.props.docsHeading, h.props.docs),

      linkCardSection(
        h,
        h.props.exploreHeading,
        SECTION_HEADING,
        h.props.explore,
        2,
        CARD_TITLE,
        CARD_DESCRIPTION,
      ),
    ),
});

/** Nothing to provide: every section arrives resolved from the route. */
export const LearnDetailPage = LearnDetailPageNoDeps;
