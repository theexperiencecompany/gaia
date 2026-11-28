import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import { FaqAccordion } from "./detailSections";
import {
  Glyph,
  LongTailTable,
  NumberedSteps,
  PersonaSEOSection,
  SectionHeader,
  TitledCardGrid,
} from "./longTailSections";
import {
  OPEN_SOURCE_CHECKLIST,
  OPEN_SOURCE_DIFFERENTIATORS,
  OPEN_SOURCE_FACTS,
  OPEN_SOURCE_FAQS,
  OPEN_SOURCE_INTEGRATIONS_CAPABILITIES,
  OPEN_SOURCE_INTEGRATIONS_DIFFERENTIATORS,
  OPEN_SOURCE_INTEGRATIONS_GITHUB,
  OPEN_SOURCE_PERSONA,
  OPEN_SOURCE_REASONS,
  OPEN_SOURCE_TABLE,
  SELF_HOST_STEPS,
} from "./openSourceContent";

/**
 * `/open-source-ai-assistant`, ported 1:1 from
 * apps/web/src/app/[locale]/(landing)/open-source-ai-assistant/OpenSourceAIClient.tsx
 * and the components it composes: `founders-demo/SectionHeader` (+ its
 * `IntegrationStrip`), the local `TitledCardGrid`, `shared/NumberedSteps`,
 * `components/seo/ComparisonTable`, `components/seo/FAQAccordion`,
 * `PersonaSEOSection` and the two `@icons` glyphs the CTA row draws.
 *
 * The route keeps the client's own page `<header>` in React above this branch
 * (plain server markup, no state), and `FinalSection` stays React below it.
 *
 * The page reads no server data, so it has no queries: the copy is a module
 * constant in `openSourceContent.ts`.
 */

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

const SECTION = "flex flex-col items-center px-6 py-20 text-center sm:py-28";
const COLUMN = "w-full max-w-3xl";

const CHECKLIST = "space-y-3 text-left";
const CHECKLIST_ITEM = "flex items-start gap-3 text-zinc-300";
const CHECKLIST_TICK = "mt-1 h-4 w-4 shrink-0 text-emerald-400";

const REASONS_CARD = "rounded-3xl bg-zinc-800/60 p-8";
const REASONS_STACK = "space-y-6 text-left";
const REASON_TITLE = "mb-1 font-semibold text-white";
const REASON_COPY = "text-sm leading-relaxed text-zinc-400";

const TABLE_SCROLL = "w-full max-w-4xl overflow-x-auto";

const CTA_ROW = "mt-6 flex flex-wrap items-center gap-4";
const CTA_PRIMARY =
  "inline-flex items-center gap-2 rounded-2xl bg-zinc-800 px-5 py-3 text-sm font-medium text-white transition hover:bg-zinc-700";
const CTA_SECONDARY =
  "inline-flex items-center gap-2 rounded-2xl border border-zinc-700 px-5 py-3 text-sm font-medium text-zinc-300 transition hover:border-zinc-500 hover:text-white";
const CTA_GLYPH = "h-4 w-4";

const FAQ = "mx-auto w-full max-w-3xl px-6 py-20 sm:py-28";
const FAQ_TITLE =
  "mb-2 text-center font-serif text-4xl font-normal text-white sm:text-5xl";
const FAQ_COPY = "mb-10 text-center text-zinc-400";

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const Differentiators = (h: H<typeof OpenSourceMessage.Type>) =>
  h.section.class(SECTION).children(
    SectionHeader(h, {
      label: "Source-Available",
      headline: "A self-hosted AI assistant that does real work",
      description:
        "Many open source AI assistant projects are chat interfaces for a model. GAIA is a full personal assistant you can run yourself: it manages email, calendar, tasks and workflows from databases on your own server.",
      integrations: OPEN_SOURCE_INTEGRATIONS_DIFFERENTIATORS,
    }),
    h.div
      .class(COLUMN)
      .children(TitledCardGrid(h, OPEN_SOURCE_DIFFERENTIATORS)),
  );

const Capabilities = (h: H<typeof OpenSourceMessage.Type>) =>
  h.section.class(SECTION).children(
    SectionHeader(h, {
      label: "Capabilities",
      headline: "What GAIA actually does for you",
      description:
        "A proactive AI assistant that handles the repetitive work across every tool you use, so you can focus on what matters.",
      integrations: OPEN_SOURCE_INTEGRATIONS_CAPABILITIES,
    }),
    h.div.class(COLUMN).children(
      h.ul.class(CHECKLIST).children(
        OPEN_SOURCE_CHECKLIST.map((item) =>
          h.li
            .key(item)
            .class(CHECKLIST_ITEM)
            .children(
              Glyph(h, "Tick02Icon", 24, CHECKLIST_TICK),
              h.span.children(item),
            ),
        ),
      ),
    ),
  );

const WhySelfHost = (h: H<typeof OpenSourceMessage.Type>) =>
  h.section.class(SECTION).children(
    SectionHeader(h, {
      label: "Why Self-Host",
      headline: "Why public source code matters for an AI assistant",
      description:
        "An assistant reads your email and acts in your accounts. Being able to read its code and choose where it runs changes how far you can trust it.",
    }),
    h.div
      .class(COLUMN)
      .children(
        h.div
          .class(REASONS_CARD)
          .children(
            h.div
              .class(REASONS_STACK)
              .children(
                OPEN_SOURCE_REASONS.map((reason) =>
                  h.div
                    .key(reason.title)
                    .children(
                      h.h3.class(REASON_TITLE).children(reason.title),
                      h.p.class(REASON_COPY).children(reason.description),
                    ),
                ),
              ),
          ),
      ),
  );

const FinePrint = (h: H<typeof OpenSourceMessage.Type>) =>
  h.section.class(SECTION).children(
    SectionHeader(h, {
      label: "The Fine Print",
      headline: "What self-hosting GAIA actually means",
      description:
        "The license, the data flow and the limits, stated plainly before you install anything.",
    }),
    h.div.class(COLUMN).children(TitledCardGrid(h, OPEN_SOURCE_FACTS)),
  );

const Comparison = (h: H<typeof OpenSourceMessage.Type>) =>
  h.section.class(SECTION).children(
    SectionHeader(h, {
      label: "Comparison",
      headline: "Self-hosted GAIA vs hosted AI assistants",
      description:
        "How GAIA compares with ChatGPT, Copilot and Notion AI on ownership, hosting and control.",
    }),
    h.div.class(TABLE_SCROLL).children(LongTailTable(h, OPEN_SOURCE_TABLE)),
  );

const SelfHosting = (h: H<typeof OpenSourceMessage.Type>) =>
  h.section.class(SECTION).children(
    SectionHeader(h, {
      label: "Self-Hosting",
      headline: "How to self-host GAIA in 3 steps",
      description:
        "No Kubernetes required. You need Docker, Node.js 20+ and an API key for OpenAI or Google Gemini.",
      integrations: OPEN_SOURCE_INTEGRATIONS_GITHUB,
    }),
    h.div.class(COLUMN).children(
      NumberedSteps(
        h,
        SELF_HOST_STEPS.map((step) => ({
          name: step.name,
          body: step.text,
        })),
      ),
      h.div.class(CTA_ROW).children(
        h.a.attr("href", "/cli").class(CTA_PRIMARY).children("Install guide"),
        h.a
          .attr("href", "https://github.com/theexperiencecompany/gaia")
          .attr("target", "_blank")
          .attr("rel", "noopener noreferrer")
          .class(CTA_PRIMARY)
          .children(
            "View on GitHub",
            Glyph(h, "ArrowUpRight01Icon", 24, CTA_GLYPH),
          ),
        h.a
          .attr("href", "https://docs.heygaia.io")
          .attr("target", "_blank")
          .attr("rel", "noopener noreferrer")
          .class(CTA_SECONDARY)
          .children(
            "Read the docs",
            Glyph(h, "ArrowUpRight01Icon", 24, CTA_GLYPH),
          ),
      ),
    ),
  );

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const OpenSourceModel = Schema.Struct({
  openFaq: Schema.NullOr(Schema.String),
  openPersonaFaq: Schema.NullOr(Schema.String),
});

export type OpenSourceModel = typeof OpenSourceModel.Type;

export const OpenSourceMessage = UiSchema.TaggedEnum({
  PressedFaq: { question: Schema.String },
  PressedPersonaFaq: { question: Schema.String },
});

const OpenSourcePageDef = Html.component({
  name: "MarketingOpenSourcePage",
  model: OpenSourceModel,
  message: OpenSourceMessage,
});

export const OpenSourcePageNoDeps = OpenSourcePageDef.make({
  init: () => ({
    openFaq: OPEN_SOURCE_FAQS[0]?.question ?? null,
    openPersonaFaq: OPEN_SOURCE_PERSONA.faqs[0]?.question ?? null,
  }),

  update: {
    PressedFaq: ($, { question }) =>
      $.evolve({
        openFaq: $.model.openFaq === question ? null : question,
      }),
    PressedPersonaFaq: ($, { question }) =>
      $.evolve({
        openPersonaFaq: $.model.openPersonaFaq === question ? null : question,
      }),
  },

  view: (h, model) =>
    h.div.class("contents").children(
      Differentiators(h),
      Capabilities(h),
      WhySelfHost(h),
      FinePrint(h),
      Comparison(h),
      SelfHosting(h),
      h.section.class(FAQ).children(
        h.h2.class(FAQ_TITLE).children("Frequently asked questions"),
        h.p
          .class(FAQ_COPY)
          .children("Common questions about self-hosting GAIA."),
        FaqAccordion(
          h,
          OPEN_SOURCE_FAQS,
          model.openFaq,
          (question) => OpenSourceMessage.PressedFaq({ question }),
          "open-source-faq",
        ),
      ),
      PersonaSEOSection(
        h,
        OPEN_SOURCE_PERSONA,
        model.openPersonaFaq,
        (question) => OpenSourceMessage.PressedPersonaFaq({ question }),
        "open-source-persona-faq",
      ),
    ),
});

/** The `View` helper type the pieces above share. */
export type OpenSourceH = H<typeof OpenSourceMessage.Type>;

/** Nothing to provide: the page has no queries and no Commands. */
export const OpenSourcePage = OpenSourcePageNoDeps;
