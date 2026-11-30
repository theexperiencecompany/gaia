import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import type { HomeFaq } from "./home.types";

// ---------------------------------------------------------------------------
// FAQ
// ---------------------------------------------------------------------------

const ACCORDION_TRIGGER =
  "flex flex-1 cursor-pointer items-center justify-between py-4 transition-all [&[data-state=open]>svg]:rotate-0 min-h-7 w-full px-2 pb-1 pt-0 text-xs font-normal text-zinc-600 hover:text-zinc-600 hover:no-underline";
const ACCORDION_INDICATOR =
  "text-default-400 transition-transform rotate-0 data-[open=true]:-rotate-90 rtl:-rotate-180 rtl:data-[open=true]:-rotate-90";

const FaqAccordionItem = <M>(
  h: H<M>,
  faq: HomeFaq,
  index: number,
  isOpen: boolean,
): View.Content<M, never> => {
  const triggerId = `home-faq-trigger-${index}`;
  const regionId = `home-faq-region-${index}`;

  return h.div
    .key(faq.question)
    .attr("data-open", isOpen ? "true" : undefined)
    .attr("data-state", isOpen ? "open" : "closed")
    .attr("data-orientation", "vertical")
    .attr("data-slot", "base")
    .attr("aria-label", faq.question)
    .children(
      h.h2
        .attr("data-open", isOpen ? "true" : undefined)
        .attr("data-state", isOpen ? "open" : "closed")
        .attr("data-orientation", "vertical")
        .attr("data-slot", "heading")
        .class("font-normal")
        .children(
          h.button
            .attr("data-open", isOpen ? "true" : undefined)
            .attr("data-state", isOpen ? "open" : "closed")
            .attr("data-orientation", "vertical")
            .attr("data-slot", "trigger")
            .attr("type", "button")
            .attr("tabindex", "0")
            .attr("id", triggerId)
            .attr("aria-expanded", isOpen ? "true" : "false")
            .attr("aria-controls", isOpen ? regionId : undefined)
            .class(ACCORDION_TRIGGER)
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
                .children(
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
                    ),
                ),
            ),
        ),
      h.section.children(
        h.div
          .attr("hidden", isOpen ? undefined : "true")
          .attr("data-open", isOpen ? "true" : undefined)
          .attr("data-state", isOpen ? "open" : "closed")
          .attr("data-orientation", "vertical")
          .attr("data-slot", "content")
          .class(
            "py-2 text-base sm:text-xl max-w-full sm:max-w-[60%] text-foreground-500 font-light mb-6",
          )
          .attr("role", "region")
          .attr("id", regionId)
          .attr("aria-labelledby", triggerId)
          .children(h.span.class("select-text").children(faq.answer)),
      ),
    );
};

export const FAQAccordion = <M>(
  h: H<M>,
  faqs: readonly HomeFaq[],
): View.Content<M, never> =>
  h.div
    .class(
      "relative flex h-fit w-full items-center justify-center px-2 py-8 sm:px-4",
    )
    .children(
      h.div.class("relative z-1 w-full max-w-7xl px-0 py-4 sm:p-8").children(
        h.div
          .class("mb-10 flex w-full flex-col items-start justify-center gap-3")
          .children(
            h.span
              .class("font-serif text-4xl sm:text-5xl lg:text-7xl font-medium")
              .children("FAQ"),
          ),
        h.div
          .class("cursor-pointer p-0!")
          .attr("data-orientation", "vertical")
          .children(
            faqs.map((faq, index) =>
              FaqAccordionItem(h, faq, index, index === 0),
            ),
          ),
      ),
    );
