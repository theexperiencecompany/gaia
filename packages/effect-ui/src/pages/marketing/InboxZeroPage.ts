import type { View } from "@effect/ui";
import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import { FaqAccordion } from "./detailSections";
import {
  INBOX_ZERO_AFTER,
  INBOX_ZERO_BEFORE,
  INBOX_ZERO_FAQS,
  INBOX_ZERO_FOUR_THINGS,
  INBOX_ZERO_INTEGRATIONS,
  INBOX_ZERO_PAIN_POINTS,
  INBOX_ZERO_PERSONA,
  INBOX_ZERO_TRIAGE_STEPS,
  INBOX_ZERO_WORKS_WITH,
} from "./inboxZeroContent";
import { PersonaSEOSection, SectionHeader } from "./longTailSections";

/**
 * `/inbox-zero-ai`, ported 1:1 from
 * apps/web/src/app/[locale]/(landing)/inbox-zero-ai/InboxZeroAiClient.tsx and
 * the components it composes: `founders-demo/SectionHeader` (+ its
 * `IntegrationStrip`), the local `AnimatedCard` wrapper (at rest), HeroUI's
 * `Chip` through the strip, `components/seo/FAQAccordion` and
 * `PersonaSEOSection`.
 *
 * The page reads no server data, so it has no queries: the copy is a module
 * constant in `inboxZeroContent.ts`. `FinalSection` stays React on the branch.
 *
 * `motion`'s entrance animations are not ported: the page renders the settled
 * frame (opacity 1, no translate), which is what a visitor sees after the
 * reveal.
 */

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

const HERO =
  "relative flex min-h-screen flex-col items-center justify-center overflow-hidden px-6 pb-16 pt-24 text-center";
const HERO_BADGE =
  "mb-6 inline-flex items-center gap-2 rounded-full border border-violet-400/20 bg-violet-400/10 px-3 py-1 text-xs font-medium text-violet-400";
const HERO_TITLE =
  "font-serif relative z-10 mb-6 max-w-4xl text-5xl font-normal leading-[1.1] text-white sm:text-6xl md:text-7xl";
const HERO_COPY =
  "relative z-10 mb-10 max-w-2xl text-xl font-light leading-relaxed text-zinc-300";

const SECTION = "flex flex-col items-center px-6 py-20 text-center sm:py-28";
const COLUMN = "w-full max-w-3xl";

const PAIN_STACK = "w-full max-w-3xl space-y-4 text-left";
const PAIN_CARD = "flex items-start gap-3 rounded-2xl bg-zinc-800/60 p-5";
const PAIN_MARK = "mt-0.5 shrink-0 text-red-400";
const PAIN_COPY = "text-lg leading-relaxed text-zinc-300";

const THING_STACK = "w-full max-w-3xl space-y-4 text-left";
const THING_CARD = "flex gap-5 rounded-2xl bg-zinc-800/60 p-6";
const THING_NUMBER = "shrink-0 font-mono text-3xl font-bold text-zinc-600";
const THING_TITLE = "mb-2 text-lg font-semibold text-white";
const THING_COPY = "text-sm leading-relaxed text-zinc-400";

const COMPARE_GRID = "grid gap-4 sm:grid-cols-2";
const BEFORE_CARD =
  "rounded-2xl border border-red-900/30 bg-red-950/20 p-6 text-left";
const AFTER_CARD =
  "rounded-2xl border border-emerald-900/30 bg-emerald-950/20 p-6 text-left";
const COMPARE_LABEL =
  "mb-4 text-sm font-semibold uppercase tracking-wide text-red-400";
const AFTER_LABEL =
  "mb-4 text-sm font-semibold uppercase tracking-wide text-emerald-400";
const COMPARE_LIST = "space-y-3";
const COMPARE_ITEM = "flex items-start gap-2 text-sm text-zinc-300";
const COMPARE_MARK = "mt-0.5 shrink-0 text-red-400";
const AFTER_MARK = "mt-0.5 shrink-0 text-emerald-400";

const STEP_LIST = "w-full max-w-3xl space-y-4 text-left";
const STEP_CARD = "flex items-start gap-4 rounded-2xl bg-zinc-800/60 p-5";
const STEP_INDEX =
  "flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-violet-400/10 text-sm font-semibold text-violet-400";
const STEP_NAME = "mb-1 font-semibold text-white";
const STEP_COPY = "text-sm leading-relaxed text-zinc-400";

const WORKS_CARD = "w-full max-w-3xl rounded-3xl bg-zinc-800/60 p-8 text-left";
const WORKS_TAGS = "mb-4 flex flex-wrap gap-2";
const WORKS_TAG = "rounded-full bg-zinc-700 px-3 py-1 text-sm text-zinc-300";
const WORKS_TAG_PENDING =
  "rounded-full border border-dashed border-zinc-600 px-3 py-1 text-sm text-zinc-500";
const WORKS_COPY = "text-sm leading-relaxed text-zinc-400";

const FAQ = "mx-auto w-full max-w-3xl px-6 py-20 sm:py-28";
const FAQ_TITLE =
  "mb-2 text-center font-serif text-4xl font-normal text-white sm:text-5xl";
const FAQ_COPY = "mb-10 text-center text-zinc-400";

const WORKSPACE_LABELS = ["Gmail (personal)", "Google Workspace", "G Suite"];

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const Hero = (h: H<typeof InboxZeroMessage.Type>) =>
  h.section
    .class(HERO)
    .children(
      h.div.class(HERO_BADGE).children("Works with Gmail & Google Workspace"),
      h.h1.class(HERO_TITLE).children("Reach Inbox Zero with AI"),
      h.p
        .class(HERO_COPY)
        .children(
          "GAIA reads every email, classifies it by urgency, drafts replies in your voice, converts action items to tasks, and archives the noise, automatically, every day.",
        ),
    );

const Problem = (h: H<typeof InboxZeroMessage.Type>) =>
  h.section.class(SECTION).children(
    SectionHeader(h, {
      label: "The Problem",
      headline: "Why inbox zero is so hard, and why existing solutions fail.",
      description:
        "The only real solution to email overload is an AI that can read, understand, and act, the way a human executive assistant would.",
      integrations: INBOX_ZERO_INTEGRATIONS,
    }),
    h.div
      .class(PAIN_STACK)
      .children(
        INBOX_ZERO_PAIN_POINTS.map((point) =>
          h.div
            .key(point)
            .class(PAIN_CARD)
            .children(
              h.span.class(PAIN_MARK).children("\u2715"),
              h.p.class(PAIN_COPY).children(point),
            ),
        ),
      ),
  );

const FourThings = (h: H<typeof InboxZeroMessage.Type>) =>
  h.section.class(SECTION).children(
    SectionHeader(h, {
      label: "What GAIA Does",
      headline: "The 4 things GAIA does to your inbox.",
      description:
        "GAIA isn't a filter. It's a full email triage system that reads, acts, and reports back.",
    }),
    h.div.class(THING_STACK).children(
      INBOX_ZERO_FOUR_THINGS.map((thing) =>
        h.div
          .key(thing.number)
          .class(THING_CARD)
          .children(
            h.span.class(THING_NUMBER).children(thing.number),
            h.div.children(
              h.h3.class(THING_TITLE).children(thing.headline),
              h.p.class(THING_COPY).children(thing.description),
            ),
          ),
      ),
    ),
  );

const CompareColumn = (
  h: H<typeof InboxZeroMessage.Type>,
  props: {
    readonly cardClass: string;
    readonly labelClass: string;
    readonly label: string;
    readonly markClass: string;
    readonly mark: string;
    readonly items: readonly string[];
  },
): View.Content<typeof InboxZeroMessage.Type, never> =>
  h.div
    .class(props.cardClass)
    .children(
      h.p.class(props.labelClass).children(props.label),
      h.ul
        .class(COMPARE_LIST)
        .children(
          props.items.map((item) =>
            h.li
              .key(item)
              .class(COMPARE_ITEM)
              .children(
                h.span.class(props.markClass).children(props.mark),
                item,
              ),
          ),
        ),
    );

const BeforeAfter = (h: H<typeof InboxZeroMessage.Type>) =>
  h.section.class(SECTION).children(
    SectionHeader(h, {
      label: "Before & After",
      headline: "Your inbox, transformed.",
      description:
        "See the difference GAIA makes from day one: less chaos, more clarity, every morning.",
    }),
    h.div.class(COLUMN).children(
      h.div.class(COMPARE_GRID).children(
        CompareColumn(h, {
          cardClass: BEFORE_CARD,
          labelClass: COMPARE_LABEL,
          label: "Before",
          markClass: COMPARE_MARK,
          mark: "\u2212",
          items: INBOX_ZERO_BEFORE,
        }),
        CompareColumn(h, {
          cardClass: AFTER_CARD,
          labelClass: AFTER_LABEL,
          label: "After",
          markClass: AFTER_MARK,
          mark: "\u2714",
          items: INBOX_ZERO_AFTER,
        }),
      ),
    ),
  );

const Setup = (h: H<typeof InboxZeroMessage.Type>) =>
  h.section.class(SECTION).children(
    SectionHeader(h, {
      label: "Setup",
      headline: "How to set up AI email triage in 3 steps.",
      description:
        "You can go from overflowing inbox to organized in under 20 minutes.",
    }),
    h.ol
      .class(STEP_LIST)
      .children(
        INBOX_ZERO_TRIAGE_STEPS.map((step, index) =>
          h.li
            .key(step.name)
            .children(
              h.div
                .class(STEP_CARD)
                .children(
                  h.span.class(STEP_INDEX).children(String(index + 1)),
                  h.div.children(
                    h.p.class(STEP_NAME).children(step.name),
                    h.p.class(STEP_COPY).children(step.text),
                  ),
                ),
            ),
        ),
      ),
  );

const WorksWith = (h: H<typeof InboxZeroMessage.Type>) =>
  h.section.class(SECTION).children(
    SectionHeader(h, {
      label: "Integrations",
      headline: "Works with Gmail and everything around it.",
      description:
        "GAIA connects natively to Gmail and Google Workspace via the official Google API. It also creates tasks in Todoist, Linear, and Notion when email action items are detected.",
      integrations: INBOX_ZERO_WORKS_WITH,
    }),
    h.div.class(WORKS_CARD).children(
      h.div.class(WORKS_TAGS).children(
        WORKSPACE_LABELS.map((label) =>
          h.span.key(label).class(WORKS_TAG).children(label),
        ),
        h.span.class(WORKS_TAG_PENDING).children("Outlook (coming soon)"),
      ),
      h.p
        .class(WORKS_COPY)
        .children(
          "Support for Outlook and other email providers is on the roadmap.",
        ),
    ),
  );

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const InboxZeroModel = Schema.Struct({
  openFaq: Schema.NullOr(Schema.String),
  openPersonaFaq: Schema.NullOr(Schema.String),
});

export type InboxZeroModel = typeof InboxZeroModel.Type;

export const InboxZeroMessage = UiSchema.TaggedEnum({
  PressedFaq: { question: Schema.String },
  PressedPersonaFaq: { question: Schema.String },
});

const InboxZeroPageDef = Html.component({
  name: "MarketingInboxZeroPage",
  model: InboxZeroModel,
  message: InboxZeroMessage,
});

export const InboxZeroPageNoDeps = InboxZeroPageDef.make({
  init: () => ({
    openFaq: INBOX_ZERO_FAQS[0]?.question ?? null,
    openPersonaFaq: INBOX_ZERO_PERSONA.faqs[0]?.question ?? null,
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
      Hero(h),
      Problem(h),
      FourThings(h),
      BeforeAfter(h),
      Setup(h),
      WorksWith(h),
      h.section.class(FAQ).children(
        h.h2.class(FAQ_TITLE).children("Frequently asked questions"),
        h.p
          .class(FAQ_COPY)
          .children("Common questions about GAIA's AI email triage."),
        FaqAccordion(
          h,
          INBOX_ZERO_FAQS,
          model.openFaq,
          (question) => InboxZeroMessage.PressedFaq({ question }),
          "inbox-zero-faq",
        ),
      ),
      PersonaSEOSection(
        h,
        INBOX_ZERO_PERSONA,
        model.openPersonaFaq,
        (question) => InboxZeroMessage.PressedPersonaFaq({ question }),
        "inbox-zero-persona-faq",
      ),
    ),
});

/** Nothing to provide: the page has no queries and no Commands. */
export const InboxZeroPage = InboxZeroPageNoDeps;
