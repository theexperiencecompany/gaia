import { UiSchema, type View } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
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
  AppSchema,
  buttonLink,
  ComboSchema,
  comboAppIcon,
  docsGuides,
  LinkCardSchema,
  linkCardSection,
  relatedAutomations,
} from "./learnAutomateSections";

/**
 * `/automate/[combo]` and `/automate/with/[app]`, ported 1:1 from
 * apps/web/src/app/[locale]/(landing)/automate/[combo]/page.tsx (with
 * `ComboSections`, `ComboContent`, `ComboHowItWorks`, `ComboLinkSections`,
 * `ComboRelatedLinks`, `RelatedAutomationsGrid`, `DocsGuidesSection`) and
 * `automate/with/[app]/page.tsx`.
 *
 * The routes resolve the translated combo/app, the marketplace hrefs the
 * integration cards point at, the compare hrefs that verifiably exist and the
 * docs guides, then hand every section over as props: this page keeps no data
 * logic, and both branches render one snapshot. `JsonLd` and `FinalSection`
 * stay React around the page.
 *
 * `relatedRows` is the combo page's per-app ring of related combos. Its heading
 * is split around the app name so the app's logo can sit inline, exactly as
 * the React `t.rich(..., { app: ... })` renders it.
 *
 * The FAQ accordion keeps the HeroUI Accordion's single-selection state.
 *
 * `next/image` is replaced by plain `<img>` at the same `src`, `width` and
 * `height`; `next/link` by the `<a href>` it renders.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const UseCaseSchema = Schema.Struct({
  title: Schema.String,
  description: Schema.String,
});

const StepSchema = Schema.Struct({
  title: Schema.String,
  description: Schema.String,
});

const RelatedRowSchema = Schema.Struct({
  /** The translated heading, split around the inline app name. */
  before: Schema.String,
  after: Schema.String,
  app: AppSchema,
  combos: Schema.Array(ComboSchema),
  allLink: Schema.NullOr(
    Schema.Struct({ href: Schema.String, label: Schema.String }),
  ),
});

const AutomateDetailProps = Schema.Struct({
  breadcrumbs: Schema.Array(CrumbSchema),
  badges: Schema.Struct({
    integration: Schema.String,
    poweredBy: Schema.String,
  }),
  heading: Schema.String,
  tagline: Schema.String,
  intro: Schema.String,
  useCases: Schema.Struct({
    heading: Schema.String,
    subtitle: Schema.String,
    items: Schema.Array(UseCaseSchema),
  }),
  howItWorks: Schema.Struct({
    heading: Schema.String,
    subtitle: Schema.String,
    steps: Schema.Array(StepSchema),
  }),
  faq: Schema.Struct({
    heading: Schema.String,
    items: Schema.Array(FaqItemSchema),
  }),
  integrations: Schema.Struct({
    heading: Schema.String,
    items: Schema.Array(LinkCardSchema),
  }),
  /** `null` when neither tool has a head-to-head or alternative page. */
  comparisons: Schema.NullOr(
    Schema.Struct({
      heading: Schema.String,
      items: Schema.Array(LinkCardSchema),
    }),
  ),
  relatedRows: Schema.Array(RelatedRowSchema),
  docs: Schema.Struct({
    heading: Schema.String,
    guides: Schema.Array(DocsGuideSchema),
  }),
  more: Schema.Struct({
    heading: Schema.String,
    description: Schema.String,
    label: Schema.String,
    href: Schema.String,
  }),
  /** Locale prefix for the related-combo hrefs. */
  hrefPrefix: Schema.optional(Schema.String),
});

export type AutomateDetailProps = typeof AutomateDetailProps.Type;

const AutomateDetailModel = Schema.Struct({
  openQuestion: Schema.NullOr(Schema.String),
});

export type AutomateDetailModel = typeof AutomateDetailModel.Type;

export const AutomateDetailMessage = UiSchema.TaggedEnum({
  PressedQuestion: { question: Schema.String },
});

type AutomateDetailH = H<typeof AutomateDetailMessage.Type>;

const FAQ_ID_PREFIX = "automate-detail-faq";

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

const BODY_SECTION = "mb-16";
const SECTION_HEADING = "mb-6 text-3xl font-semibold text-white";
const SUB_HEADING = "mb-6 text-2xl font-semibold text-white";
const LEAD_HEADING = "mb-2 text-3xl font-semibold text-white";
const LEAD_COPY = "mb-8 text-zinc-400";

const CARD =
  "rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50";
const CARD_TITLE =
  "mb-2 text-lg font-medium text-white transition-colors group-hover:text-primary";
const CARD_DESCRIPTION = "text-sm leading-relaxed text-zinc-400";

const USE_CASE_NUMBER =
  "flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-primary/20 text-sm font-semibold text-primary";
const STEP_NUMBER =
  "flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-primary/20 font-semibold text-primary";

// `HubGroupSection`'s heading class on this page.
const RELATED_HEADING = "text-2xl font-semibold text-white";
// The docs block's `headingClassName` on this page.
const DOCS_HEADING = "mb-6 text-2xl font-semibold text-white";

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const useCasesSection = (
  h: AutomateDetailH,
  useCases: AutomateDetailProps["useCases"],
) =>
  h.section.class(BODY_SECTION).children(
    h.h2.class(LEAD_HEADING).children(useCases.heading),
    h.p.class(LEAD_COPY).children(useCases.subtitle),
    h.div.class("grid gap-4 sm:grid-cols-2 lg:grid-cols-3").children(
      useCases.items.map((useCase, index) =>
        h.div
          .key(useCase.title)
          .class(CARD)
          .children(
            h.div
              .class("mb-3 flex items-start gap-3")
              .children(
                h.span.class(USE_CASE_NUMBER).children(String(index + 1)),
                h.h3
                  .class("text-base font-semibold text-white")
                  .children(useCase.title),
              ),
            h.p
              .class("text-sm leading-relaxed text-zinc-400")
              .children(useCase.description),
          ),
      ),
    ),
  );

const howItWorksSection = (
  h: AutomateDetailH,
  howItWorks: AutomateDetailProps["howItWorks"],
) =>
  h.section.class(BODY_SECTION).children(
    h.h2.class(LEAD_HEADING).children(howItWorks.heading),
    h.p.class(LEAD_COPY).children(howItWorks.subtitle),
    h.ol.class("space-y-6").children(
      howItWorks.steps.map((step, index) =>
        h.li
          .key(step.title)
          .class("flex gap-5")
          .children(
            h.div.class(STEP_NUMBER).children(String(index + 1)),
            h.div.children(
              h.h3
                .class("mb-1 text-lg font-semibold text-white")
                .children(step.title),
              h.p
                .class("leading-relaxed text-zinc-400")
                .children(step.description),
            ),
          ),
      ),
    ),
  );

/** The rich heading: `More automations with <app icon> AppName`. */
const relatedHeading = (
  h: AutomateDetailH,
  row: AutomateDetailProps["relatedRows"][number],
): View.Children<typeof AutomateDetailMessage.Type, never> => [
  row.before,
  h.span
    .class("inline-flex items-center gap-2 align-middle")
    .children(comboAppIcon(h, row.app), row.after),
];

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const AutomateDetailPageDef = Html.component({
  name: "MarketingAutomateDetailPage",
  props: AutomateDetailProps,
  model: AutomateDetailModel,
  message: AutomateDetailMessage,
});

export const AutomateDetailPageNoDeps = AutomateDetailPageDef.make({
  init: ($) => ({ openQuestion: $.props.faq.items[0]?.question ?? null }),

  update: {
    PressedQuestion: ($, { question }) =>
      $.evolve({
        openQuestion: $.model.openQuestion === question ? null : question,
      }),
  },

  view: (h, model) => {
    const rows: (View.Content<
      typeof AutomateDetailMessage.Type,
      never
    > | null)[] = h.props.relatedRows.map((row) =>
      relatedAutomations(
        h,
        relatedHeading(h, row),
        RELATED_HEADING,
        row.combos,
        row.allLink,
        h.props.hrefPrefix ?? "",
      ),
    );

    return h.article.class("mx-auto max-w-4xl px-6 pt-36 pb-24").children(
      Breadcrumbs(h, "mb-8", h.props.breadcrumbs),

      h.header
        .class("mb-16")
        .children(
          h.div
            .class("mb-4 flex flex-wrap items-center gap-3")
            .children(
              h.span
                .class(
                  "inline-flex items-center rounded-full bg-zinc-800 px-3 py-1 text-xs font-medium text-zinc-400",
                )
                .children(h.props.badges.integration),
              h.span
                .class(
                  "inline-flex items-center rounded-full bg-primary/10 px-3 py-1 text-xs font-medium text-primary",
                )
                .children(h.props.badges.poweredBy),
            ),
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
        .class(BODY_SECTION)
        .children(
          Prose(h, h.props.intro, "text-lg leading-relaxed text-zinc-300"),
        ),

      useCasesSection(h, h.props.useCases),
      howItWorksSection(h, h.props.howItWorks),

      h.section.class(BODY_SECTION).children(
        h.h2.class(SECTION_HEADING).children(h.props.faq.heading),
        FaqAccordion(
          h,
          h.props.faq.items,
          model.openQuestion,
          (question) => AutomateDetailMessage.PressedQuestion({ question }),
          FAQ_ID_PREFIX,
        ),
      ),

      linkCardSection(
        h,
        h.props.integrations.heading,
        SUB_HEADING,
        h.props.integrations.items,
        2,
        CARD_TITLE,
        CARD_DESCRIPTION,
      ),

      h.props.comparisons === null
        ? null
        : linkCardSection(
            h,
            h.props.comparisons.heading,
            SUB_HEADING,
            h.props.comparisons.items,
            2,
            CARD_TITLE,
            CARD_DESCRIPTION,
          ),

      rows,

      docsGuides(h, h.props.docs.heading, h.props.docs.guides, DOCS_HEADING),

      h.section
        .class(BODY_SECTION)
        .children(
          h.div
            .class("rounded-3xl bg-zinc-800 p-8")
            .children(
              h.h2
                .class("mb-3 text-2xl font-semibold text-white")
                .children(h.props.more.heading),
              h.p
                .class("mb-6 leading-relaxed text-zinc-400")
                .children(h.props.more.description),
              buttonLink(h, h.props.more.href, h.props.more.label, "full"),
            ),
        ),
    );
  },
});

/** Nothing to provide: every section arrives resolved from the route. */
export const AutomateDetailPage = AutomateDetailPageNoDeps;

// ---------------------------------------------------------------------------
// /automate/with/[app]
// ---------------------------------------------------------------------------

const AutomateAppProps = Schema.Struct({
  breadcrumbs: Schema.Array(CrumbSchema),
  app: AppSchema,
  title: Schema.String,
  subtitle: Schema.String,
  heading: Schema.String,
  combos: Schema.Array(ComboSchema),
  /** Locale prefix for the combo hrefs. */
  hrefPrefix: Schema.optional(Schema.String),
});

export type AutomateAppProps = typeof AutomateAppProps.Type;

const AutomateAppModel = Schema.Struct({});

export type AutomateAppModel = typeof AutomateAppModel.Type;

export const AutomateAppMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
});

const AutomateAppPageDef = Html.component({
  name: "MarketingAutomateAppPage",
  props: AutomateAppProps,
  model: AutomateAppModel,
  message: AutomateAppMessage,
});

export const AutomateAppPageNoDeps = AutomateAppPageDef.make({
  init: () => ({}),

  update: {
    NothingChanged: ($) => $.model,
  },

  view: (h) =>
    h.div.class("mx-auto max-w-5xl px-6 pt-36 pb-24").children(
      Breadcrumbs(h, "mb-8", h.props.breadcrumbs),

      h.header
        .class("mb-16")
        .children(
          h.h1
            .class(
              "mb-4 flex flex-col items-start gap-4 font-serif text-4xl font-normal text-white sm:flex-row sm:items-center sm:text-5xl md:text-6xl",
            )
            .children(comboAppIcon(h, h.props.app, 48), h.props.title),
          h.p
            .class("max-w-2xl text-xl text-zinc-400")
            .children(h.props.subtitle),
        ),

      relatedAutomations(
        h,
        [h.props.heading],
        RELATED_HEADING,
        h.props.combos,
        null,
        h.props.hrefPrefix ?? "",
      ),
    ),
});

/** Nothing to provide: the app page's one grid arrives resolved. */
export const AutomateAppPage = AutomateAppPageNoDeps;
