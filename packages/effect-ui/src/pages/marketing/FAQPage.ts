import type { View } from "@effect/ui";
import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";

/**
 * `/faq`, ported 1:1 from
 * `apps/web/src/features/faq/components/FAQPageClient.tsx`. The React page
 * renders one HeroUI light Accordion over `getAllFAQs()`, first item expanded,
 * content kept mounted, and the shared FinalSection below it.
 *
 * FinalSection stays React on the branch: it is landing chrome shared with
 * every marketing route, and its scroll-triggered text animation and image
 * depend on React state the preview does not own.
 *
 * The accordion reproduces HeroUI's resting DOM and single-selection toggle.
 * Framer Motion's collapsed height (0, overflow hidden) is replaced by the
 * `hidden` attribute: same resting pixels, and the closed answer stays out of
 * the accessibility tree.
 */

export const FaqItemSchema = Schema.Struct({
  question: Schema.String,
  answer: Schema.String,
});

export type FaqItem = typeof FaqItemSchema.Type;

const FaqProps = Schema.Struct({ faqs: Schema.Array(FaqItemSchema) });

export type FaqProps = typeof FaqProps.Type;

const FaqModel = Schema.Struct({
  openQuestion: Schema.NullOr(Schema.String),
});

export type FaqModel = typeof FaqModel.Type;

export const FaqMessage = UiSchema.TaggedEnum({
  PressedQuestion: { question: Schema.String },
});

// `accordion({ variant: "light", className: "cursor-pointer p-0!" })` from
// @heroui/theme: base `px-2`, fullWidth `w-full`, then the call site's classes.
const ACCORDION = "px-2 w-full cursor-pointer p-0!";

// `accordionItem()`'s trigger slot with `disableAnimation: false` merged.
const TRIGGER =
  "flex py-4 w-full h-full gap-3 outline-solid outline-transparent items-center tap-highlight-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 transition-opacity";

const INDICATOR =
  "text-default-400 transition-transform rotate-0 data-[open=true]:-rotate-90 rtl:-rotate-180 rtl:data-[open=true]:-rotate-90";

const SECTION = "flex min-h-screen w-screen justify-center py-28 pt-40";

const Chevron = <M>(h: H<M>) =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attr("height", "1em")
    .attr("role", "presentation")
    .attr("viewBox", "0 0 24 24")
    .attr("width", "1em")
    .children(
      h.path
        .attr("d", "M15.5 19l-7-7 7-7")
        .attr("stroke", "currentColor")
        .attr("stroke-linecap", "round")
        .attr("stroke-linejoin", "round")
        .attr("stroke-width", "1.5"),
    );

const AccordionItem = (
  h: H<typeof FaqMessage.Type>,
  faq: FaqItem,
  index: number,
  isOpen: boolean,
): View.Content<typeof FaqMessage.Type, never> => {
  const triggerId = `faq-trigger-${index}`;
  const regionId = `faq-region-${index}`;

  return h.div
    .class("")
    .attr("data-open", isOpen ? "true" : "false")
    .attr("data-disabled", "false")
    .attr("data-slot", "base")
    .children(
      h.h2
        .class("font-normal")
        .attr("data-open", isOpen ? "true" : "false")
        .attr("data-disabled", "false")
        .attr("data-slot", "heading")
        .children(
          h.button
            .class(TRIGGER)
            .attr("type", "button")
            .attr("id", triggerId)
            .attr("aria-expanded", isOpen ? "true" : "false")
            .attr("aria-controls", isOpen ? regionId : undefined)
            .attr("data-open", isOpen ? "true" : "false")
            .attr("data-focus", "false")
            .attr("data-focus-visible", "false")
            .attr("data-disabled", "false")
            .attr("data-hover", "false")
            .attr("data-pressed", "false")
            .attr("data-slot", "trigger")
            .on("click", FaqMessage.PressedQuestion({ question: faq.question }))
            .children(
              h.div
                .class("flex-1 flex flex-col text-start cursor-pointer")
                .children(
                  h.span
                    .class("text-foreground text-2xl")
                    .attr("data-open", isOpen ? "true" : "false")
                    .attr("data-disabled", "false")
                    .attr("data-slot", "title")
                    .children(faq.question),
                ),
              h.span
                .class(INDICATOR)
                .attr("aria-hidden", "true")
                .attr("data-open", isOpen ? "true" : "false")
                .attr("data-disabled", "false")
                .attr("data-slot", "indicator")
                .children(Chevron(h)),
            ),
        ),
      h.section.children(
        h.div
          .class("py-2 text-xl max-w-[90%] text-foreground-500 font-light mb-6")
          .attr("hidden", isOpen ? undefined : "true")
          .attr("role", "region")
          .attr("id", regionId)
          .attr("aria-labelledby", triggerId)
          .attr("data-open", isOpen ? "true" : "false")
          .attr("data-disabled", "false")
          .attr("data-slot", "content")
          .children(h.span.class("select-text").children(faq.answer)),
      ),
    );
};

const FAQPageDef = Html.component({
  name: "MarketingFAQPage",
  props: FaqProps,
  model: FaqModel,
  message: FaqMessage,
});

export const FAQPageNoDeps = FAQPageDef.make({
  init: ($) => ({
    openQuestion: $.props.faqs[0]?.question ?? null,
  }),

  update: {
    PressedQuestion: ($, { question }) =>
      $.evolve({
        openQuestion: $.model.openQuestion === question ? null : question,
      }),
  },

  view: (h, model) => {
    const rows: View.Content<typeof FaqMessage.Type>[] = [];
    h.props.faqs.forEach((faq, index) => {
      rows.push(
        AccordionItem(h, faq, index, model.openQuestion === faq.question),
      );
      if (index < h.props.faqs.length - 1) {
        rows.push(
          h.hr
            .class("shrink-0 bg-divider border-none w-full h-divider")
            .attr("role", "separator")
            .attr("data-orientation", "horizontal"),
        );
      }
    });

    return h.div
      .class(SECTION)
      .children(
        h.div
          .class("w-full max-w-5xl")
          .children(
            h.div
              .class("mb-16 flex flex-col items-start justify-center gap-4")
              .children(
                h.h1
                  .class("font-serif text-7xl font-medium tracking-tight")
                  .children("Frequently Asked Questions"),
                h.p
                  .class("text-xl text-foreground-500")
                  .children(
                    "Everything you need to know about GAIA and how it works.",
                  ),
              ),
            h.div
              .class(ACCORDION)
              .attr("data-orientation", "vertical")
              .children(rows),
          ),
      );
  },
});

/** Nothing to provide: the page reads its questions from props. */
export const FAQPage = FAQPageNoDeps;
