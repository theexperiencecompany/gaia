import type { View } from "@effect/ui";
import type { PricingH } from "./pricing.types";
import { PricingMessage } from "./pricing.types";

// ---------------------------------------------------------------------------
// FAQ accordion
// ---------------------------------------------------------------------------

const ACCORDION = "px-2 w-full cursor-pointer p-0!";
const ACCORDION_TRIGGER =
  "flex py-4 w-full h-full gap-3 items-center tap-highlight-transparent outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 transition-opacity";
const ACCORDION_INDICATOR =
  "text-default-400 transition-transform rotate-0 data-[open=true]:-rotate-90 rtl:-rotate-180 rtl:data-[open=true]:-rotate-90";

const AccordionChevron = (h: PricingH) =>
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

const FaqAccordionItem = (
  h: PricingH,
  faq: { readonly question: string; readonly answer: string },
  index: number,
  isOpen: boolean,
) => {
  const triggerId = `pricing-faq-trigger-${index}`;
  const regionId = `pricing-faq-region-${index}`;

  return h.div
    .attr("data-open", isOpen ? "true" : undefined)
    .attr("data-slot", "base")
    .attr("aria-label", faq.question)
    .children(
      h.h2
        .attr("data-open", isOpen ? "true" : undefined)
        .attr("data-slot", "heading")
        .class("font-normal")
        .children(
          h.button
            .attr("data-open", isOpen ? "true" : undefined)
            .attr("data-slot", "trigger")
            .attr("type", "button")
            .attr("tabindex", "0")
            .attr("id", triggerId)
            .attr("aria-expanded", isOpen ? "true" : "false")
            .attr("aria-controls", isOpen ? regionId : undefined)
            .class(ACCORDION_TRIGGER)
            .on(
              "click",
              PricingMessage.PressedQuestion({ question: faq.question }),
            )
            .children(
              h.div
                .class("flex-1 flex flex-col text-start cursor-pointer")
                .children(
                  h.span
                    .attr("data-open", isOpen ? "true" : undefined)
                    .attr("data-slot", "title")
                    .class("text-foreground text-lg sm:text-2xl")
                    .children(faq.question),
                ),
              h.span
                .attr("aria-hidden", "true")
                .attr("data-open", isOpen ? "true" : undefined)
                .attr("data-slot", "indicator")
                .class(ACCORDION_INDICATOR)
                .children(AccordionChevron(h)),
            ),
        ),
      h.section.children(
        h.div
          .attr("hidden", isOpen ? undefined : "true")
          .attr("data-open", isOpen ? "true" : undefined)
          .attr("data-slot", "content")
          .class(
            "py-2 text-base sm:text-xl max-w-full sm:max-w-[60%] text-foreground-500 font-light mb-6",
          )
          .attr("role", "group")
          .attr("id", regionId)
          .attr("aria-labelledby", triggerId)
          .children(h.span.class("select-text").children(faq.answer)),
      ),
    );
};

export const PricingFaq = (
  h: PricingH,
  faqs: readonly { readonly question: string; readonly answer: string }[],
  openQuestion: string | null,
) => {
  const rows: View.Content<typeof PricingMessage.Type, never>[] = [];
  faqs.forEach((faq, index) => {
    rows.push(FaqAccordionItem(h, faq, index, openQuestion === faq.question));
    if (index < faqs.length - 1) {
      rows.push(
        h.hr
          .class("shrink-0 bg-divider border-none w-full h-divider")
          .attr("role", "separator"),
      );
    }
  });

  return h.div
    .class(
      "relative mb-10 w-full max-w-7xl overflow-hidden rounded-4xl bg-zinc-900/50 px-8 backdrop-blur-sm",
    )
    .children(
      h.div
        .class(
          "relative flex h-fit w-full items-center justify-center px-2 py-8 sm:px-4",
        )
        .children(
          h.div
            .class("relative z-1 w-full max-w-7xl px-0 py-4 sm:p-8")
            .children(
              h.div
                .class(
                  "mb-10 flex w-full flex-col items-start justify-center gap-3",
                )
                .children(
                  h.span
                    .class(
                      "font-serif text-4xl sm:text-5xl lg:text-7xl font-medium",
                    )
                    .children("FAQ"),
                ),
              h.div
                .class(ACCORDION)
                .attr("data-orientation", "vertical")
                .children(rows),
            ),
        ),
    );
};
