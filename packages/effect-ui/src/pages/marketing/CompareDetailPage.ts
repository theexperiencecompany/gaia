import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import {
  Breadcrumbs,
  BulletList,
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
 * `/compare/[slug]`, ported 1:1 from
 * apps/web/src/app/[locale]/(landing)/compare/[slug]/page.tsx and its
 * `CompareLinkSections`.
 *
 * The route resolves the comparison, its translations, the related
 * comparisons/personas, the marketplace CTA and the docs guides — the same
 * snapshot the React branch renders — and hands the finished sections over as
 * props, so this page keeps no data logic of its own. Everything that is
 * conditional in React is `NullOr` here and renders nothing when absent.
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

const CompareDetailProps = Schema.Struct({
  breadcrumbs: Schema.Array(CrumbSchema),
  heading: Schema.String,
  description: Schema.String,
  intro: Schema.String,
  comparison: ComparisonTablePropsSchema,
  advantages: Schema.Struct({
    gaiaHeading: Schema.String,
    competitorHeading: Schema.String,
    gaia: Schema.Array(Schema.String),
    competitor: Schema.Array(Schema.String),
  }),
  verdict: Schema.Struct({
    heading: Schema.String,
    text: Schema.String,
  }),
  connect: Schema.NullOr(ConnectSchema),
  faq: Schema.Struct({
    heading: Schema.String,
    faqs: Schema.Array(FaqItemSchema),
  }),
  alternativeLink: Schema.NullOr(
    Schema.Struct({
      prefix: Schema.String,
      label: Schema.String,
      href: Schema.String,
    }),
  ),
  relatedComparisons: Schema.NullOr(RelatedSchema),
  relatedPersonas: Schema.NullOr(RelatedSchema),
  docs: Schema.Struct({
    heading: Schema.String,
    guides: Schema.Array(DocsGuideSchema),
  }),
  explore: RelatedSchema,
});

export type CompareDetailProps = typeof CompareDetailProps.Type;

const CompareDetailModel = Schema.Struct({
  openQuestion: Schema.NullOr(Schema.String),
});

export type CompareDetailModel = typeof CompareDetailModel.Type;

export const CompareDetailMessage = UiSchema.TaggedEnum({
  PressedQuestion: { question: Schema.String },
});

type CompareDetailH = H<typeof CompareDetailMessage.Type>;

const FAQ_ID_PREFIX = "compare-detail-faq";

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const RelatedSection = (
  h: CompareDetailH,
  related: { readonly heading: string; readonly items: readonly LinkCard[] },
  titleClass: string,
  descriptionClass: string,
) =>
  h.section
    .class("mb-16")
    .children(
      SectionHeading(h, related.heading),
      LinkCardGrid(h, related.items, 3, titleClass, descriptionClass),
    );

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const CompareDetailPageDef = Html.component({
  name: "MarketingCompareDetailPage",
  props: CompareDetailProps,
  model: CompareDetailModel,
  message: CompareDetailMessage,
});

export const CompareDetailPageNoDeps = CompareDetailPageDef.make({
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
            .children(h.props.description),
        ),
      h.section
        .class("mb-16")
        .children(
          Prose(h, h.props.intro, "text-lg leading-relaxed text-zinc-300"),
        ),
      h.section
        .class("mb-16")
        .children(
          SectionHeading(h, h.props.comparison.heading),
          ComparisonTable(h, h.props.comparison),
        ),
      h.div
        .class("mb-16 grid gap-8 md:grid-cols-2")
        .children(
          h.section.children(
            h.h2
              .class("mb-4 text-2xl font-semibold text-emerald-400")
              .children(h.props.advantages.gaiaHeading),
            BulletList(h, h.props.advantages.gaia, "gaia"),
          ),
          h.section.children(
            h.h2
              .class("mb-4 text-2xl font-semibold text-zinc-400")
              .children(h.props.advantages.competitorHeading),
            BulletList(h, h.props.advantages.competitor, "muted"),
          ),
        ),
      h.section
        .class("mb-16 rounded-3xl bg-zinc-800 p-8")
        .children(
          h.h2
            .class("mb-4 text-2xl font-semibold text-white")
            .children(h.props.verdict.heading),
          Prose(
            h,
            h.props.verdict.text,
            "text-lg leading-relaxed text-zinc-300",
          ),
        ),
      h.props.connect ? ConnectSection(h, h.props.connect) : null,
      h.section.class("mb-16").children(
        SectionHeading(h, h.props.faq.heading),
        FaqAccordion(
          h,
          h.props.faq.faqs,
          model.openQuestion,
          (question) => CompareDetailMessage.PressedQuestion({ question }),
          FAQ_ID_PREFIX,
        ),
      ),
      h.props.alternativeLink
        ? CrossLink(
            h,
            h.props.alternativeLink.prefix,
            h.props.alternativeLink.label,
            h.props.alternativeLink.href,
          )
        : null,
      h.props.relatedComparisons
        ? RelatedSection(
            h,
            h.props.relatedComparisons,
            "mb-1 text-base font-medium text-white group-hover:text-primary",
            "text-xs text-zinc-400",
          )
        : null,
      h.props.relatedPersonas
        ? RelatedSection(
            h,
            h.props.relatedPersonas,
            "mb-2 text-base font-medium text-white group-hover:text-primary",
            "line-clamp-2 text-xs leading-relaxed text-zinc-400",
          )
        : null,
      DocsGuides(h, h.props.docs.heading, h.props.docs.guides),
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
export const CompareDetailPage = CompareDetailPageNoDeps;
