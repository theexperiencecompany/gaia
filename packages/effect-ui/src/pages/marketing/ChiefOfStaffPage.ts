import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import {
  CHIEF_OF_STAFF_CAPABILITIES,
  CHIEF_OF_STAFF_DAY,
  CHIEF_OF_STAFF_FAQS,
  CHIEF_OF_STAFF_INTEGRATIONS,
  CHIEF_OF_STAFF_PERSONA,
  CHIEF_OF_STAFF_WHO_ITS_FOR,
} from "./chiefOfStaffContent";
import { FaqAccordion } from "./detailSections";
import {
  FlatBlackButton,
  PersonaSEOSection,
  PrimaryChip,
  ProgressiveBackground,
  SectionHeader,
} from "./longTailSections";

/**
 * `/ai-chief-of-staff`, ported 1:1 from
 * apps/web/src/app/[locale]/(landing)/ai-chief-of-staff/AiChiefOfStaffClient.tsx
 * and the components it composes: `ProgressiveImage`, HeroUI's `Chip`,
 * `founders-demo/SectionHeader` (+ `IntegrationStrip`), `GetStartedButton`,
 * `components/seo/FAQAccordion` and `PersonaSEOSection`.
 *
 * The page reads no server data, so it has no queries: the copy is a module
 * constant in `chiefOfStaffContent.ts`. `FinalSection` stays React on the
 * branch: it is landing chrome shared with every marketing route.
 *
 * `motion`'s entrance animations are not ported: the page renders the settled
 * frame (opacity 1, no translate), which is what a visitor sees after the
 * reveal. The CTA keeps the analytics-free resting button; its `track` call and
 * the `/signup` link are the only interactive gaps.
 */

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

const HERO =
  "relative flex min-h-screen flex-col items-center justify-center overflow-hidden px-6 pb-16 pt-24 text-center";
const HERO_BACKDROP = "absolute inset-0 -z-10";
const HERO_CHIP = "relative z-10 mb-6";
const HERO_TITLE =
  "font-serif relative z-10 mb-6 max-w-4xl text-5xl font-normal leading-[1.1] text-white sm:text-6xl md:text-7xl";
const HERO_COPY =
  "relative z-10 mb-10 max-w-2xl text-xl font-light leading-relaxed text-white";
const HERO_CTA = "relative z-10";

const SECTION = "flex flex-col items-center px-6 py-20 text-center sm:py-28";
const COLUMN = "w-full max-w-3xl";
const LEFT_COLUMN = "w-full max-w-3xl text-left";

const CAPABILITY_GRID = "grid gap-4 text-left sm:grid-cols-2";
const CAPABILITY_CARD = "rounded-2xl bg-zinc-800/60 p-6";
const CAPABILITY_TITLE = "mb-2 font-semibold text-white";
const CAPABILITY_COPY = "text-sm leading-relaxed text-zinc-400";

const WHO_STACK = "space-y-4 text-left";
const WHO_CARD = "flex items-start gap-4 rounded-2xl bg-zinc-800/60 p-6";
const WHO_TICK = "mt-0.5 shrink-0 text-emerald-400";
const WHO_TITLE = "font-semibold text-white";
const WHO_COPY = "mt-1 text-sm leading-relaxed text-zinc-400";

const DAY_STACK = "space-y-0";
const DAY_ROW = "flex gap-6";
const DAY_RAIL = "flex flex-col items-center";
const DAY_INDEX =
  "flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-zinc-800 text-xs font-semibold text-zinc-300";
const DAY_CONNECTOR = "mt-1 h-full w-px bg-zinc-700";
const DAY_BODY = "pb-8";
const DAY_META = "mb-1 flex items-center gap-3";
const DAY_TIME = "text-sm font-medium text-zinc-500";
const DAY_LABEL =
  "rounded-full bg-zinc-800 px-2 py-0.5 text-xs font-medium text-zinc-300";
const DAY_COPY = "text-zinc-300";

const FAQ = "mx-auto w-full max-w-3xl px-6 py-20 sm:py-28";
const FAQ_TITLE =
  "mb-2 text-center font-serif text-4xl font-normal text-white sm:text-5xl";
const FAQ_COPY = "mb-10 text-center text-zinc-400";

const WALLPAPER = "/images/wallpapers/bands_gradient_1";

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const Hero = (h: H<typeof ChiefOfStaffMessage.Type>) =>
  h.section.class(HERO).children(
    h.div.class(HERO_BACKDROP).children(
      ProgressiveBackground(h, {
        webpSrc: `${WALLPAPER}.webp`,
        pngSrc: `${WALLPAPER}.png`,
        alt: "Gradient background",
      }),
    ),
    h.div
      .class(HERO_CHIP)
      .children(PrimaryChip(h, "For founders, executives & senior ICs")),
    h.h1
      .class(HERO_TITLE)
      .children(
        "Your AI Chief of Staff",
        h.br,
        "Runs your day before you ask.",
      ),
    h.p
      .class(HERO_COPY)
      .children(
        "A great chief of staff handles your operational overhead so you can focus on what only you can do. GAIA does the same: for a fraction of the cost, available 24/7, with no ramp-up time.",
      ),
    h.div
      .class(HERO_CTA)
      .children(
        FlatBlackButton(h, { href: "/signup", label: "See it in action" }),
      ),
  );

const Capabilities = (h: H<typeof ChiefOfStaffMessage.Type>) =>
  h.section.class(SECTION).children(
    SectionHeader(h, {
      label: "Chief of Staff",
      headline: "How GAIA fills the chief of staff role.",
      description:
        "Most founders and executives can't afford a $150K to $300K human chief of staff. GAIA handles the operational layer (inbox triage, meeting prep, follow-ups, and briefings) starting immediately, no ramp-up required.",
      integrations: CHIEF_OF_STAFF_INTEGRATIONS,
    }),
    h.div
      .class(COLUMN)
      .children(
        h.div
          .class(CAPABILITY_GRID)
          .children(
            CHIEF_OF_STAFF_CAPABILITIES.map((capability) =>
              h.div
                .key(capability.headline)
                .class(CAPABILITY_CARD)
                .children(
                  h.h3.class(CAPABILITY_TITLE).children(capability.headline),
                  h.p.class(CAPABILITY_COPY).children(capability.body),
                ),
            ),
          ),
      ),
  );

const WhoItsFor = (h: H<typeof ChiefOfStaffMessage.Type>) =>
  h.section.class(SECTION).children(
    SectionHeader(h, {
      label: "Who It's For",
      headline: "Built for people who run things.",
      description:
        "If you spend more than 2 hours a day on email, meeting prep, follow-ups, and operational coordination, GAIA is for you.",
      integrations: CHIEF_OF_STAFF_INTEGRATIONS,
    }),
    h.div.class(COLUMN).children(
      h.div.class(WHO_STACK).children(
        CHIEF_OF_STAFF_WHO_ITS_FOR.map((item) =>
          h.div
            .key(item.title)
            .class(WHO_CARD)
            .children(
              h.span.class(WHO_TICK).children("\u2714"),
              h.div.children(
                h.p.class(WHO_TITLE).children(item.title),
                h.p.class(WHO_COPY).children(item.description),
              ),
            ),
        ),
      ),
    ),
  );

const DayInTheLife = (h: H<typeof ChiefOfStaffMessage.Type>) =>
  h.section.class(SECTION).children(
    SectionHeader(h, {
      label: "Day in the Life",
      headline: "What your workday looks like with GAIA.",
      description:
        "GAIA runs in the background from the moment you wake up. Here's what a typical day looks like when you have an AI chief of staff handling the operational layer.",
      integrations: CHIEF_OF_STAFF_INTEGRATIONS,
    }),
    h.div.class(LEFT_COLUMN).children(
      h.div.class(DAY_STACK).children(
        CHIEF_OF_STAFF_DAY.map((block, index) =>
          h.div
            .key(block.time)
            .class(DAY_ROW)
            .children(
              h.div
                .class(DAY_RAIL)
                .children(
                  h.div.class(DAY_INDEX).children(String(index + 1)),
                  index < CHIEF_OF_STAFF_DAY.length - 1
                    ? h.div.class(DAY_CONNECTOR)
                    : null,
                ),
              h.div
                .class(DAY_BODY)
                .children(
                  h.div
                    .class(DAY_META)
                    .children(
                      h.span.class(DAY_TIME).children(block.time),
                      h.span.class(DAY_LABEL).children(block.label),
                    ),
                  h.p.class(DAY_COPY).children(block.description),
                ),
            ),
        ),
      ),
    ),
  );

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const ChiefOfStaffModel = Schema.Struct({
  openFaq: Schema.NullOr(Schema.String),
  openPersonaFaq: Schema.NullOr(Schema.String),
});

export type ChiefOfStaffModel = typeof ChiefOfStaffModel.Type;

export const ChiefOfStaffMessage = UiSchema.TaggedEnum({
  PressedFaq: { question: Schema.String },
  PressedPersonaFaq: { question: Schema.String },
});

const ChiefOfStaffPageDef = Html.component({
  name: "MarketingChiefOfStaffPage",
  model: ChiefOfStaffModel,
  message: ChiefOfStaffMessage,
});

export const ChiefOfStaffPageNoDeps = ChiefOfStaffPageDef.make({
  init: () => ({
    openFaq: CHIEF_OF_STAFF_FAQS[0]?.question ?? null,
    openPersonaFaq: CHIEF_OF_STAFF_PERSONA.faqs[0]?.question ?? null,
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

  view: (h, model) => {
    const faqSection = h.section.class(FAQ).children(
      h.h2.class(FAQ_TITLE).children("Frequently asked questions"),
      h.p
        .class(FAQ_COPY)
        .children(
          "Everything you need to know about GAIA as your AI chief of staff.",
        ),
      FaqAccordion(
        h,
        CHIEF_OF_STAFF_FAQS,
        model.openFaq,
        (question) => ChiefOfStaffMessage.PressedFaq({ question }),
        "chief-of-staff-faq",
      ),
    );

    return h.div.class("contents").children(
      Hero(h),
      Capabilities(h),
      WhoItsFor(h),
      DayInTheLife(h),
      faqSection,
      PersonaSEOSection(
        h,
        CHIEF_OF_STAFF_PERSONA,
        model.openPersonaFaq,
        (question) => ChiefOfStaffMessage.PressedPersonaFaq({ question }),
        "chief-of-staff-persona-faq",
      ),
    );
  },
});

/** Nothing to provide: the page has no queries and no Commands. */
export const ChiefOfStaffPage = ChiefOfStaffPageNoDeps;
