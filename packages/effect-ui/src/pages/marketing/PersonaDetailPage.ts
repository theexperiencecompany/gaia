import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import { resolveToolIcon } from "../workflows/workflowPresentation";
import { FaqAccordion, FaqItemSchema } from "./detailSections";
import { BreadcrumbSchema, heroBreadcrumbs } from "./heroBreadcrumbs";
import { iconSvg } from "./hubIcons";

/**
 * `/for/[persona]`, ported 1:1 from the generic branch of
 * apps/web/src/app/[locale]/(landing)/for/[persona]/page.tsx: the
 * PageBreadcrumbs trail, hero, intro, pain points, "How GAIA helps", the
 * integration chip row, the FAQ accordion, the related comparisons, the other
 * roles, and Explore More. FinalSection stays React below the page.
 *
 * The route resolves every string (translations, persona JSON, marketplace
 * integrations, related comparisons and roles) before the branch renders, so
 * the page holds no data of its own. The featured personas
 * (`startup-founders` and friends) keep their bespoke React client and never
 * reach this page.
 *
 * The one control is the FAQ accordion: the first answer starts open and one
 * answer is open at a time, as `FAQAccordion` does.
 *
 * `next/link` becomes the `<a href>` it renders; `next/image` is not used here.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const IntegrationSchema = Schema.Struct({
  slug: Schema.String,
  /** `integrationId`, what the icon resolver reads. */
  id: Schema.String,
  name: Schema.String,
  iconUrl: Schema.optional(Schema.NullOr(Schema.String)),
});

const ComparisonCardSchema = Schema.Struct({
  href: Schema.String,
  /** The rendered "GAIA vs {competitor}" title. */
  title: Schema.String,
  tagline: Schema.String,
});

const RelatedRoleSchema = Schema.Struct({
  href: Schema.String,
  label: Schema.String,
});

const ExploreCardSchema = Schema.Struct({
  href: Schema.String,
  title: Schema.String,
  description: Schema.String,
});

const PersonaDetailProps = Schema.Struct({
  breadcrumbs: Schema.Array(BreadcrumbSchema),
  heading: Schema.String,
  metaDescription: Schema.String,
  intro: Schema.String,
  challengesHeading: Schema.String,
  painPoints: Schema.Array(Schema.String),
  helpsHeading: Schema.String,
  helps: Schema.Array(
    Schema.Struct({ title: Schema.String, description: Schema.String }),
  ),
  integrationsHeading: Schema.String,
  integrationsDescription: Schema.String,
  integrations: Schema.Array(IntegrationSchema),
  faqHeading: Schema.String,
  faqs: Schema.Array(FaqItemSchema),
  comparisonsHeading: Schema.String,
  comparisons: Schema.Array(ComparisonCardSchema),
  relatedHeading: Schema.String,
  related: Schema.Array(RelatedRoleSchema),
  exploreHeading: Schema.String,
  explore: Schema.Array(ExploreCardSchema),
});

export type PersonaDetailProps = typeof PersonaDetailProps.Type;

const PersonaDetailModel = Schema.Struct({
  openQuestion: Schema.NullOr(Schema.String),
});

export type PersonaDetailModel = typeof PersonaDetailModel.Type;

export const PersonaDetailMessage = UiSchema.TaggedEnum({
  PressedQuestion: { question: Schema.String },
});

type PersonaDetailH = H<typeof PersonaDetailMessage.Type>;

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

// HeroUI Chip variant="flat" size="md" + "bg-zinc-800 text-zinc-300".
const INTEGRATION_CHIP =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-7 text-small rounded-full bg-zinc-800 text-zinc-300";
const CHIP_CONTENT = "flex-1 text-inherit font-normal px-2";

const ROLE_CARD =
  "group rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50";
const ROLE_TITLE =
  "text-lg font-medium text-white transition-colors group-hover:text-primary";
const COMPARISON_TITLE =
  "mb-1 text-base font-medium text-white group-hover:text-primary";
const EXPLORE_TITLE =
  "mb-2 text-lg font-medium text-white transition-colors group-hover:text-primary";
const EXPLORE_COPY = "text-sm leading-relaxed text-zinc-400";

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const SectionHeading = (h: PersonaDetailH, text: string) =>
  h.h2.class("mb-6 text-3xl font-semibold text-white").children(text);

/**
 * `getToolCategoryIcon(integrationId, { size: 16, showBackground: false },
 * iconUrl)`, then the chip's `max-h-[80%]` clone.
 */
const integrationIcon = (h: PersonaDetailH, integration: Integration) => {
  const config = resolveToolIcon(integration.id);

  if (config && !config.isImage) {
    return iconSvg(h, config.icon, {
      width: 16,
      height: 16,
      className: `max-h-[80%] ${config.iconColor}`,
    });
  }

  const src =
    config?.isImage && config.logoPath
      ? config.logoPath
      : (integration.iconUrl ?? null);
  if (src === null) return null;

  const isSvg = src.toLowerCase().endsWith(".svg");
  return isSvg
    ? h.img
        .attr("alt", `${integration.id} Icon`)
        .attr("width", "16")
        .attr("height", "16")
        .class("max-h-[80%] aspect-square rounded-[18%] object-contain")
        .attr("src", src)
    : h.img
        .attr("alt", `${integration.id} Icon`)
        .attr("width", "48")
        .attr("height", "48")
        .class("max-h-[80%] aspect-square rounded-[18%] object-contain")
        .style({ width: "16px", height: "16px" })
        .attr("src", src);
};

type Integration = typeof IntegrationSchema.Type;

const IntegrationBadge = (h: PersonaDetailH, integration: Integration) =>
  h.a
    .attr("href", `/marketplace/${integration.slug}`)
    .children(
      h.div
        .class(INTEGRATION_CHIP)
        .children(
          integrationIcon(h, integration),
          h.span.class(CHIP_CONTENT).children(integration.name),
        ),
    );

const PainPoint = (h: PersonaDetailH, point: string) =>
  h.div
    .key(point)
    .class("flex items-start gap-3 rounded-2xl bg-zinc-800 p-5")
    .children(
      h.span.class("mt-0.5 shrink-0 text-red-400").children("−"),
      h.p.class("leading-relaxed text-zinc-300").children(point),
    );

const HelpCard = (
  h: PersonaDetailH,
  feature: { readonly title: string; readonly description: string },
) =>
  h.div
    .key(feature.title)
    .class("rounded-3xl bg-zinc-800 p-6")
    .children(
      h.h3
        .class("mb-3 text-lg font-medium text-emerald-400")
        .children(feature.title),
      h.p.class("leading-relaxed text-zinc-400").children(feature.description),
    );

/** `RelatedComparisonsGrid`; the React component renders nothing without cards. */
const ComparisonsSection = (h: PersonaDetailH, props: PersonaDetailProps) =>
  props.comparisons.length === 0
    ? null
    : h.section
        .class("mb-16")
        .children(
          SectionHeading(h, props.comparisonsHeading),
          h.div
            .class("grid gap-4 sm:grid-cols-3")
            .children(
              props.comparisons.map((comparison) =>
                h.a
                  .key(comparison.href)
                  .attr("href", comparison.href)
                  .class(ROLE_CARD)
                  .children(
                    h.h3.class(COMPARISON_TITLE).children(comparison.title),
                    h.p
                      .class("text-xs text-zinc-400")
                      .children(comparison.tagline),
                  ),
              ),
            ),
        );

/** `RelatedRoles`: the roles next to this one in the catalogue. */
const RelatedRolesSection = (h: PersonaDetailH, props: PersonaDetailProps) =>
  h.section
    .class("mb-16")
    .children(
      SectionHeading(h, props.relatedHeading),
      h.div
        .class("grid gap-4 sm:grid-cols-2")
        .children(
          props.related.map((role) =>
            h.a
              .key(role.href)
              .attr("href", role.href)
              .class(ROLE_CARD)
              .children(h.h3.class(ROLE_TITLE).children(role.label)),
          ),
        ),
    );

const ExploreSection = (h: PersonaDetailH, props: PersonaDetailProps) =>
  h.section
    .class("mb-16")
    .children(
      SectionHeading(h, props.exploreHeading),
      h.div
        .class("grid gap-4 sm:grid-cols-2")
        .children(
          props.explore.map((card) =>
            h.a
              .key(card.href)
              .attr("href", card.href)
              .class(ROLE_CARD)
              .children(
                h.h3.class(EXPLORE_TITLE).children(card.title),
                h.p.class(EXPLORE_COPY).children(card.description),
              ),
          ),
        ),
    );

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const PersonaDetailPageDef = Html.component({
  name: "MarketingPersonaDetailPage",
  props: PersonaDetailProps,
  model: PersonaDetailModel,
  message: PersonaDetailMessage,
});

export const PersonaDetailPageNoDeps = PersonaDetailPageDef.make({
  init: ($) => ({
    openQuestion: $.props.faqs[0]?.question ?? null,
  }),

  update: {
    PressedQuestion: ($, { question }) =>
      $.evolve({
        openQuestion: $.model.openQuestion === question ? null : question,
      }),
  },

  view: (h, model) =>
    h.article.class("mx-auto max-w-4xl px-6 pt-36 pb-24").children(
      heroBreadcrumbs(h, h.props.breadcrumbs, "mb-8"),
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
            .children(h.props.metaDescription),
        ),
      h.section
        .class("mb-16")
        .children(
          h.p
            .class("text-lg leading-relaxed text-zinc-300")
            .children(h.props.intro),
        ),
      h.section
        .class("mb-16")
        .children(
          SectionHeading(h, h.props.challengesHeading),
          h.div
            .class("space-y-4")
            .children(h.props.painPoints.map((point) => PainPoint(h, point))),
        ),
      h.section
        .class("mb-16")
        .children(
          SectionHeading(h, h.props.helpsHeading),
          h.div
            .class("grid gap-6 md:grid-cols-2")
            .children(h.props.helps.map((feature) => HelpCard(h, feature))),
        ),
      h.section
        .class("mb-16")
        .children(
          SectionHeading(h, h.props.integrationsHeading),
          h.p
            .class("mb-6 text-zinc-400")
            .children(h.props.integrationsDescription),
          h.div
            .class("flex flex-wrap gap-3")
            .children(
              h.props.integrations.map((integration) =>
                IntegrationBadge(h, integration),
              ),
            ),
        ),
      h.section.class("mb-16").children(
        SectionHeading(h, h.props.faqHeading),
        FaqAccordion(
          h,
          h.props.faqs,
          model.openQuestion,
          (question) => PersonaDetailMessage.PressedQuestion({ question }),
          "persona-faq",
        ),
      ),
      ComparisonsSection(h, h.props),
      RelatedRolesSection(h, h.props),
      ExploreSection(h, h.props),
    ),
});

/** Nothing to provide: the page reads its content from props. */
export const PersonaDetailPage = PersonaDetailPageNoDeps;
