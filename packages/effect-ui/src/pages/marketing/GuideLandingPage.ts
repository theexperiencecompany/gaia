import type { View } from "@effect/ui";
import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import { Breadcrumbs, FaqAccordion, FaqItemSchema } from "./detailSections";

/**
 * The six `/ai-assistant-*` and `/how-to-use-*` guides, ported 1:1 from
 * `apps/web/src/components/seo/GuideLanding.tsx` and the children it composes:
 * `GuideLandingSections` (`GuideHeader`, `GuideBodySection`),
 * `GuideLandingSteps` (`GuideStepList`, `GuideLimitList`),
 * `GuideLandingClosing` (`GuideFaqSection`, `GuideRelatedLinks`) and
 * `components/seo/FAQAccordion`.
 *
 * Every route renders the same template over its own
 * `public/data/guides/{slug}.json`, so one parameterized page serves all six:
 * the route loads the guide and hands it over, which keeps the JSON the single
 * source of truth for both branches.
 *
 * No entrance animation is ported: the React page is static markup, so this is
 * the resting DOM. `next/link` becomes the `<a href>` it renders.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const GuideSectionSchema = Schema.Struct({
  heading: Schema.String,
  paragraphs: Schema.Array(Schema.String),
  bullets: Schema.optional(Schema.Array(Schema.String)),
});

const GuideStepSchema = Schema.Struct({
  name: Schema.String,
  text: Schema.String,
});

const GuideLinkSchema = Schema.Struct({
  href: Schema.String,
  label: Schema.String,
  description: Schema.String,
});

export const GuideDataSchema = Schema.Struct({
  breadcrumbName: Schema.String,
  heading: Schema.String,
  /** The page's direct answer, above the first section. */
  answer: Schema.String,
  sections: Schema.Array(GuideSectionSchema),
  steps: Schema.optional(
    Schema.Struct({
      heading: Schema.String,
      items: Schema.Array(GuideStepSchema),
    }),
  ),
  limits: Schema.optional(
    Schema.Struct({
      heading: Schema.String,
      items: Schema.Array(Schema.String),
    }),
  ),
  faqs: Schema.Array(FaqItemSchema),
  related: Schema.Array(GuideLinkSchema),
});

export type GuideData = typeof GuideDataSchema.Type;

const GuideModel = Schema.Struct({
  openFaq: Schema.NullOr(Schema.String),
});

export type GuideModel = typeof GuideModel.Type;

export const GuideMessage = UiSchema.TaggedEnum({
  PressedFaq: { question: Schema.String },
});

type GuideH = H<typeof GuideMessage.Type>;

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

const ARTICLE = "mx-auto max-w-4xl px-6 pt-36 pb-24";
const HEADER = "mb-16";
const TITLE = "mb-6 font-serif text-5xl font-normal text-white md:text-6xl";
const ANSWER_BOX = "rounded-3xl bg-zinc-800 p-8";
const ANSWER = "text-xl leading-relaxed text-zinc-200";

const SECTION = "mb-16";
const SECTION_TITLE = "mb-4 text-3xl font-semibold text-white";
const SECTION_BODY = "space-y-4 text-lg leading-relaxed text-zinc-300";
const SECTION_BULLETS =
  "mt-6 list-disc space-y-2 pl-6 text-lg leading-relaxed text-zinc-300";

const STEPS_TITLE = "mb-6 text-3xl font-semibold text-white";
const STEP_LIST = "space-y-4";
const STEP_CARD = "rounded-2xl bg-zinc-800 p-5";
const STEP_NAME = "mb-2 text-lg font-medium text-white";
const STEP_TEXT = "leading-relaxed text-zinc-400";

const LIMITS = "mb-16 rounded-3xl bg-zinc-800 p-8";
const LIMITS_TITLE = "mb-4 text-2xl font-semibold text-white";
const LIMITS_LIST =
  "list-disc space-y-2 pl-6 text-lg leading-relaxed text-zinc-300";

const RELATED_GRID = "grid gap-4 sm:grid-cols-2";
const RELATED_CARD =
  "group rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50";
const RELATED_TITLE =
  "mb-2 text-lg font-medium text-white transition-colors group-hover:text-primary";
const RELATED_COPY = "text-sm leading-relaxed text-zinc-400";

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const BodySection = (
  h: GuideH,
  section: GuideData["sections"][number],
): View.Content<typeof GuideMessage.Type, never> =>
  h.section
    .key(section.heading)
    .class(SECTION)
    .children(
      h.h2.class(SECTION_TITLE).children(section.heading),
      h.div
        .class(SECTION_BODY)
        .children(
          section.paragraphs.map((paragraph) =>
            h.p.key(paragraph).children(paragraph),
          ),
        ),
      section.bullets === undefined
        ? null
        : h.ul
            .class(SECTION_BULLETS)
            .children(
              section.bullets.map((bullet) =>
                h.li.key(bullet).children(bullet),
              ),
            ),
    );

const StepList = (
  h: GuideH,
  steps: NonNullable<GuideData["steps"]>,
): View.Content<typeof GuideMessage.Type, never> =>
  h.section.class(SECTION).children(
    h.h2.class(STEPS_TITLE).children(steps.heading),
    h.ol.class(STEP_LIST).children(
      steps.items.map((step, index) =>
        h.li
          .key(step.name)
          .class(STEP_CARD)
          .children(
            h.h3.class(STEP_NAME).children(`${index + 1}. ${step.name}`),
            h.p.class(STEP_TEXT).children(step.text),
          ),
      ),
    ),
  );

const LimitList = (
  h: GuideH,
  limits: NonNullable<GuideData["limits"]>,
): View.Content<typeof GuideMessage.Type, never> =>
  h.section
    .class(LIMITS)
    .children(
      h.h2.class(LIMITS_TITLE).children(limits.heading),
      h.ul
        .class(LIMITS_LIST)
        .children(limits.items.map((item) => h.li.key(item).children(item))),
    );

const RelatedLinks = (
  h: GuideH,
  links: GuideData["related"],
): View.Content<typeof GuideMessage.Type, never> =>
  h.section
    .class(SECTION)
    .children(
      h.h2.class(STEPS_TITLE).children("Keep reading"),
      h.div
        .class(RELATED_GRID)
        .children(
          links.map((link) =>
            h.a
              .key(link.href)
              .attr("href", link.href)
              .class(RELATED_CARD)
              .children(
                h.h3.class(RELATED_TITLE).children(link.label),
                h.p.class(RELATED_COPY).children(link.description),
              ),
          ),
        ),
    );

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const GuideLandingPageDef = Html.component({
  name: "MarketingGuideLandingPage",
  props: GuideDataSchema,
  model: GuideModel,
  message: GuideMessage,
});

export const GuideLandingPageNoDeps = GuideLandingPageDef.make({
  init: ($) => ({ openFaq: $.props.faqs[0]?.question ?? null }),

  update: {
    PressedFaq: ($, { question }) =>
      $.evolve({
        openFaq: $.model.openFaq === question ? null : question,
      }),
  },

  view: (h, model) =>
    h.article.class(ARTICLE).children(
      Breadcrumbs(h, "mb-8", [
        { label: "Home", href: "/" },
        { label: h.props.breadcrumbName, href: null },
      ]),
      h.header
        .class(HEADER)
        .children(
          h.h1.class(TITLE).children(h.props.heading),
          h.div
            .class(ANSWER_BOX)
            .children(h.p.class(ANSWER).children(h.props.answer)),
        ),
      h.props.sections.map((section) => BodySection(h, section)),
      h.props.steps === undefined ? null : StepList(h, h.props.steps),
      h.props.limits === undefined ? null : LimitList(h, h.props.limits),
      h.section.class(SECTION).children(
        h.h2.class(STEPS_TITLE).children("Common questions"),
        FaqAccordion(
          h,
          h.props.faqs,
          model.openFaq,
          (question) => GuideMessage.PressedFaq({ question }),
          "guide-faq",
        ),
      ),
      RelatedLinks(h, h.props.related),
    ),
});

/** Nothing to provide: the page reads its guide from props. */
export const GuideLandingPage = GuideLandingPageNoDeps;
