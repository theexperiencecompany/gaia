import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import {
  Breadcrumbs,
  ComparisonTable,
  ComparisonTablePropsSchema,
  ConnectSection,
  CrossLink,
  CrumbSchema,
  DocsGuideSchema,
  DocsGuides,
  FaqAccordion,
  FaqItemSchema,
  type LinkCard,
  LinkCardGrid,
  LinkCardSchema,
  Prose,
  SectionHeading,
} from "./detailSections";

/**
 * `/alternative-to/[slug]`, ported 1:1 from
 * apps/web/src/app/[locale]/(landing)/alternative-to/[slug]/page.tsx and its
 * `AlternativeArticle`.
 *
 * The route resolves the alternative, its translations, the related
 * alternatives/comparisons, the marketplace CTA and the docs guides — the same
 * snapshot the React branch renders — and hands the finished sections over as
 * props. Sections React renders conditionally (the comparison table when the
 * slug has rows, the CTA when the marketplace has it, both related-link grids,
 * the cross-link when the sibling page exists) are `NullOr` here and render
 * nothing when absent.
 *
 * The FAQ accordion keeps its own single-selection state, as the HeroUI
 * Accordion does: the first answer starts open and a second press closes it.
 * `next/link` is replaced by the `<a href>` it renders; the route passes the
 * already-localized hrefs, so both branches link to the same URLs.
 *
 * FinalSection stays React in the branch: it is landing chrome shared with
 * every marketing route.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const ConnectSchema = Schema.Struct({
  heading: Schema.String,
  description: Schema.String,
  href: Schema.String,
  label: Schema.String,
});

const RelatedSchema = Schema.Struct({
  heading: Schema.String,
  items: Schema.Array(LinkCardSchema),
});

const AlternativeDetailProps = Schema.Struct({
  breadcrumbs: Schema.Array(CrumbSchema),
  heading: Schema.String,
  tagline: Schema.String,
  whyPeopleLook: Schema.String,
  painPoints: Schema.Struct({
    heading: Schema.String,
    items: Schema.Array(Schema.String),
  }),
  fit: Schema.Struct({
    heading: Schema.String,
    subtitle: Schema.String,
    score: Schema.Number,
  }),
  replaces: Schema.Struct({
    heading: Schema.String,
    items: Schema.Array(Schema.String),
  }),
  comparison: Schema.NullOr(ComparisonTablePropsSchema),
  gaiaAdvantages: Schema.Struct({
    heading: Schema.String,
    items: Schema.Array(Schema.String),
  }),
  migration: Schema.Struct({
    heading: Schema.String,
    steps: Schema.Array(Schema.String),
  }),
  faq: Schema.Struct({
    heading: Schema.String,
    faqs: Schema.Array(FaqItemSchema),
  }),
  connect: Schema.NullOr(ConnectSchema),
  relatedAlternatives: Schema.NullOr(RelatedSchema),
  relatedComparisons: Schema.NullOr(RelatedSchema),
  docs: Schema.Struct({
    heading: Schema.String,
    guides: Schema.Array(DocsGuideSchema),
  }),
  comparisonLink: Schema.NullOr(
    Schema.Struct({
      prefix: Schema.String,
      label: Schema.String,
      href: Schema.String,
    }),
  ),
  explore: RelatedSchema,
});

export type AlternativeDetailProps = typeof AlternativeDetailProps.Type;

const AlternativeDetailModel = Schema.Struct({
  openQuestion: Schema.NullOr(Schema.String),
});

export type AlternativeDetailModel = typeof AlternativeDetailModel.Type;

export const AlternativeDetailMessage = UiSchema.TaggedEnum({
  PressedQuestion: { question: Schema.String },
});

type AlternativeDetailH = H<typeof AlternativeDetailMessage.Type>;

const FAQ_ID_PREFIX = "alternative-detail-faq";

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const FitScorePips = (h: AlternativeDetailH, score: number) =>
  h.div.class("flex items-center gap-1.5").children(
    [0, 1, 2, 3, 4].map((index) =>
      h.span
        .key(`pip-${index}`)
        .class(
          `inline-block h-3 w-3 rounded-full ${index < score ? "bg-emerald-400" : "bg-zinc-700"}`,
        ),
    ),
    h.span.class("ml-1 text-sm text-zinc-400").children(`${score}/5`),
  );

const CheckList = (h: AlternativeDetailH, items: readonly string[]) =>
  h.ul
    .class("space-y-3")
    .children(
      items.map((item, index) =>
        h.li
          .key(String(index))
          .class("flex items-start gap-3 text-zinc-300")
          .children(
            h.span.class("mt-1 text-emerald-400 shrink-0").children("\u2714"),
            h.span.children(item),
          ),
      ),
    );

const PainPointList = (h: AlternativeDetailH, items: readonly string[]) =>
  h.ul
    .class("space-y-4")
    .children(
      items.map((point, index) =>
        h.li
          .key(String(index))
          .class(
            "flex items-start gap-3 rounded-2xl bg-zinc-800 p-4 text-zinc-300",
          )
          .children(
            h.span.class("mt-0.5 text-red-400 shrink-0").children("\u2212"),
            h.span.children(point),
          ),
      ),
    );

const MigrationSteps = (h: AlternativeDetailH, steps: readonly string[]) =>
  h.ol.class("space-y-4").children(
    steps.map((step, index) =>
      h.li
        .key(String(index))
        .class("flex items-start gap-4 rounded-2xl bg-zinc-800 p-5")
        .children(
          h.span
            .class(
              "flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-emerald-400/10 text-sm font-semibold text-emerald-400",
            )
            .children(String(index + 1)),
          h.span.class("mt-1 text-zinc-300").children(step),
        ),
    ),
  );

const AdvantageList = (h: AlternativeDetailH, items: readonly string[]) =>
  h.ul
    .class("space-y-3")
    .children(
      items.map((advantage, index) =>
        h.li
          .key(String(index))
          .class("flex items-start gap-3 text-zinc-300")
          .children(
            h.span.class("mt-1 text-emerald-400 shrink-0").children("+"),
            h.span.children(advantage),
          ),
      ),
    );

const RelatedSection = (
  h: AlternativeDetailH,
  related: { readonly heading: string; readonly items: readonly LinkCard[] },
) =>
  h.section
    .class("mb-16")
    .children(
      SectionHeading(h, related.heading),
      LinkCardGrid(
        h,
        related.items,
        3,
        "mb-1 text-base font-medium text-white group-hover:text-primary",
        "text-xs text-zinc-400",
      ),
    );

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const AlternativeDetailPageDef = Html.component({
  name: "MarketingAlternativeDetailPage",
  props: AlternativeDetailProps,
  model: AlternativeDetailModel,
  message: AlternativeDetailMessage,
});

export const AlternativeDetailPageNoDeps = AlternativeDetailPageDef.make({
  init: ($) => ({
    openQuestion: $.props.faq.faqs[0]?.question ?? null,
  }),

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
              "mb-4 font-serif text-5xl font-normal text-white md:text-6xl",
            )
            .children(h.props.heading),
          h.p
            .class("text-xl leading-relaxed text-zinc-400")
            .children(h.props.tagline),
        ),
      h.section
        .class("mb-16")
        .children(
          Prose(
            h,
            h.props.whyPeopleLook,
            "text-lg leading-relaxed text-zinc-300",
          ),
        ),
      h.section
        .class("mb-16")
        .children(
          SectionHeading(h, h.props.painPoints.heading),
          PainPointList(h, h.props.painPoints.items),
        ),
      h.section
        .class("mb-16 rounded-3xl bg-zinc-800 p-8")
        .children(
          h.h2
            .class("mb-2 text-2xl font-semibold text-white")
            .children(h.props.fit.heading),
          h.p
            .class("mb-4 text-sm text-zinc-500")
            .children(h.props.fit.subtitle),
          FitScorePips(h, h.props.fit.score),
        ),
      h.section
        .class("mb-16")
        .children(
          SectionHeading(h, h.props.replaces.heading),
          CheckList(h, h.props.replaces.items),
        ),
      h.props.comparison
        ? h.section
            .class("mb-16")
            .children(
              SectionHeading(h, h.props.comparison.heading),
              ComparisonTable(h, h.props.comparison),
            )
        : null,
      h.section
        .class("mb-16")
        .children(
          SectionHeading(h, h.props.gaiaAdvantages.heading),
          AdvantageList(h, h.props.gaiaAdvantages.items),
        ),
      h.section
        .class("mb-16")
        .children(
          SectionHeading(h, h.props.migration.heading),
          MigrationSteps(h, h.props.migration.steps),
        ),
      h.section.class("mb-16").children(
        SectionHeading(h, h.props.faq.heading),
        FaqAccordion(
          h,
          h.props.faq.faqs,
          model.openQuestion,
          (question) => AlternativeDetailMessage.PressedQuestion({ question }),
          FAQ_ID_PREFIX,
        ),
      ),
      h.props.connect ? ConnectSection(h, h.props.connect) : null,
      h.props.relatedAlternatives
        ? RelatedSection(h, h.props.relatedAlternatives)
        : null,
      h.props.relatedComparisons
        ? RelatedSection(h, h.props.relatedComparisons)
        : null,
      DocsGuides(h, h.props.docs.heading, h.props.docs.guides),
      h.props.comparisonLink
        ? CrossLink(
            h,
            h.props.comparisonLink.prefix,
            h.props.comparisonLink.label,
            h.props.comparisonLink.href,
          )
        : null,
      h.section
        .class("mb-16")
        .children(
          SectionHeading(h, h.props.explore.heading),
          LinkCardGrid(
            h,
            h.props.explore.items,
            2,
            "mb-2 text-lg font-medium text-white transition-colors group-hover:text-primary",
            "text-sm leading-relaxed text-zinc-400",
          ),
        ),
    ),
});

/** Nothing to provide: the page reads its content from props. */
export const AlternativeDetailPage = AlternativeDetailPageNoDeps;
