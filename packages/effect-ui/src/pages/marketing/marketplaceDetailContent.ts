import type { View } from "@effect/ui";
import { detailGlyph } from "./detailIcons";
import type {
  MarketplaceDetailH,
  MarketplaceDetailMessageType,
  MarketplaceDetailModel,
  PublicIntegration,
} from "./marketplaceDetail.types";
import { MarketplaceDetailMessage } from "./marketplaceDetail.types";
import {
  ACCORDION,
  ACCORDION_CONTENT,
  ACCORDION_DIVIDER,
  ACCORDION_INDICATOR,
  ACCORDION_TITLE,
  ACCORDION_TRIGGER,
  CROSS_LINK,
  CROSS_LINKS,
  CTA_BUTTON,
  CTA_COPY,
  CTA_SECTION,
  CTA_TITLE,
  FAQ_SECTION,
  RICH,
  SECTION,
  SECTION_COPY,
  SECTION_TITLE,
  STEP,
  STEP_BODY,
  STEP_NUMBER,
  STEP_NUMBER_WRAP,
  STEP_TITLE,
  STEPS,
} from "./marketplaceDetailClasses";
import { AccordionChevron } from "./marketplaceUi";

export const integrationUseCases = (
  h: MarketplaceDetailH,
  integration: PublicIntegration,
): View.Content<MarketplaceDetailMessageType, never> | null => {
  const useCases = integration.content?.useCases ?? [];
  if (useCases.length === 0) return null;

  return h.section.class(SECTION).children(
    h.div.children(
      h.h2.class(SECTION_TITLE).children("What you can do with GAIA"),
      h.p
        .class(SECTION_COPY)
        .children(
          "GAIA connects to it via MCP (Model Context Protocol) and exposes every action as a natural-language command. Tell GAIA what you want and it handles the rest, automatically.",
        ),
    ),
    h.ul.class("space-y-3").children(
      useCases.map((useCase) =>
        h.li
          .key(useCase)
          .class("flex items-start gap-3 text-zinc-300 text-sm")
          .children(
            detailGlyph(
              h,
              "CheckmarkCircleIcon",
              20,
              "mt-0.5 flex-shrink-0 h-5 w-5 text-[#00bbff]",
            ),
            useCase,
          ),
      ),
    ),
  );
};

const faqAccordion = (
  h: MarketplaceDetailH,
  faqs: readonly { readonly question: string; readonly answer: string }[],
  openQuestion: string | null,
): View.Content<MarketplaceDetailMessageType, never> => {
  const rows: View.Content<typeof MarketplaceDetailMessage.Type, never>[] = [];

  faqs.forEach((faq, index) => {
    const isOpen = openQuestion === faq.question;
    const triggerId = `marketplace-faq-trigger-${index}`;
    const regionId = `marketplace-faq-region-${index}`;

    rows.push(
      h.div
        .key(faq.question)
        .attr("data-open", isOpen ? "true" : undefined)
        .attr("data-slot", "base")
        .attr("aria-label", faq.question)
        .children(
          h.h2
            .attr("data-open", isOpen ? "true" : undefined)
            .attr("data-slot", "heading")
            .children(
              h.button
                .attr("data-open", isOpen ? "true" : undefined)
                .attr("data-slot", "trigger")
                .attr("type", "button")
                .attr("tabindex", "0")
                .attr("data-react-aria-pressable", "true")
                .attr("id", triggerId)
                .attr("aria-expanded", isOpen ? "true" : "false")
                .attr("aria-controls", isOpen ? regionId : undefined)
                .class(ACCORDION_TRIGGER)
                .on(
                  "click",
                  MarketplaceDetailMessage.PressedFaq({
                    question: faq.question,
                  }),
                )
                .children(
                  h.div.class("flex-1 flex flex-col text-start").children(
                    h.span
                      .attr("data-open", isOpen ? "true" : undefined)
                      .attr("data-slot", "title")
                      .class(ACCORDION_TITLE)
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
              .attr("id", regionId)
              .attr("role", "group")
              .attr("aria-labelledby", triggerId)
              .class(ACCORDION_CONTENT)
              .children(faq.answer),
          ),
        ),
    );

    if (index < faqs.length - 1) {
      rows.push(
        h.hr
          .class(ACCORDION_DIVIDER)
          .attr("role", "separator")
          .attr("data-orientation", "horizontal"),
      );
    }
  });

  return h.div
    .class(ACCORDION)
    .attr("data-orientation", "vertical")
    .children(rows);
};

export const integrationRichContent = (
  h: MarketplaceDetailH,
  integration: PublicIntegration,
  model: MarketplaceDetailModel,
  comparisonSlug: string | null,
  alternativeSlug: string | null,
): View.Content<MarketplaceDetailMessageType, never> => {
  const howItWorks = integration.content?.howItWorks ?? [];
  const faqs = integration.content?.faqs ?? [];

  return h.div.class(RICH).children(
    howItWorks.length === 0
      ? null
      : h.section.class(SECTION).children(
          h.div.children(
            h.h2.class(SECTION_TITLE).children("How it works"),
            h.p
              .class(SECTION_COPY)
              .children(
                "Set up the automation in three simple steps, no code required.",
              ),
          ),
          h.ol.class(STEPS).children(
            howItWorks.map((step, index) =>
              h.li
                .key(step.title)
                .class(STEP)
                .children(
                  h.div
                    .class(STEP_NUMBER_WRAP)
                    .children(
                      h.span.class(STEP_NUMBER).children(String(index + 1)),
                    ),
                  h.div.children(
                    h.p.class(STEP_TITLE).children(step.title),
                    h.p.class(STEP_BODY).children(step.body),
                  ),
                ),
            ),
          ),
        ),
    faqs.length === 0
      ? null
      : h.section
          .class(FAQ_SECTION)
          .children(
            h.div.children(
              h.h2.class(SECTION_TITLE).children("Frequently asked questions"),
              h.p
                .class(SECTION_COPY)
                .children(
                  "Everything you need to know about connecting it to GAIA.",
                ),
            ),
            faqAccordion(h, faqs, model.openFaq),
          ),
    h.section.class(CTA_SECTION).children(
      h.h2
        .class(CTA_TITLE)
        .children("GAIA connects this integration with your entire stack"),
      h.p
        .class(CTA_COPY)
        .children(
          `This integration is just one piece of the puzzle. GAIA integrates with the rest of your tools across ${integration.category.toLowerCase()}, communication, productivity, and more, letting you build cross-tool automations in plain English without writing a single line of code.`,
        ),
      h.a
        .attr("href", "/marketplace")
        .attr("tabindex", "0")
        .attr("data-react-aria-pressable", "true")
        .class(CTA_BUTTON)
        .children(
          "Browse all integrations",
          detailGlyph(h, "ArrowRight02Icon", 24, "h-3.5 w-3.5"),
        ),
    ),
    comparisonSlug === null && alternativeSlug === null
      ? null
      : h.div
          .class(CROSS_LINKS)
          .children(
            comparisonSlug === null
              ? null
              : h.p.children(
                  "Evaluating your options? ",
                  h.a
                    .attr("href", `/compare/${comparisonSlug}`)
                    .class(CROSS_LINK)
                    .children(`Compare GAIA vs ${integration.name}`),
                ),
            alternativeSlug === null
              ? null
              : h.p.children(
                  "Looking to switch? ",
                  h.a
                    .attr("href", `/alternative-to/${alternativeSlug}`)
                    .class(CROSS_LINK)
                    .children(`Best ${integration.name} alternative guide`),
                ),
          ),
  );
};
