/** Every FAQ answer is in the server HTML, collapsed or not, so the page shows crawlers what its FAQPage schema claims. */
import { renderToString } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import InboxZeroAiClient from "@/app/[locale]/(landing)/inbox-zero-ai/InboxZeroAiClient";

import FAQAccordion from "@/components/seo/FAQAccordion";
import FAQPageClient from "@/features/faq/components/FAQPageClient";
import { INBOX_ZERO_FAQS } from "@/features/landing/data/landingFaqs";
import { FAQAccordion as HomepageFAQAccordion } from "@/features/pricing/components/FAQAccordion";

vi.mock("next/image", () => ({ default: () => null }));

const FAQS = [
  { question: "First question?", answer: "The first answer is open." },
  { question: "Second question?", answer: "The second answer starts closed." },
  { question: "Third question?", answer: "The third answer starts closed." },
];

describe("FAQ answers in server HTML", () => {
  it.each([
    ["FAQAccordion", () => renderToString(<FAQAccordion faqs={FAQS} />)],
    ["FAQPageClient", () => renderToString(<FAQPageClient faqs={FAQS} />)],
    [
      "HomepageFAQAccordion",
      () => renderToString(<HomepageFAQAccordion faqs={FAQS} />),
    ],
  ])("%s renders every answer", (_name, render) => {
    const html = render();
    for (const { answer } of FAQS) expect(html).toContain(answer);
  });

  it("shows on /inbox-zero-ai every FAQ answer its FAQPage schema claims", () => {
    const html = renderToString(<InboxZeroAiClient />);
    for (const { answer } of INBOX_ZERO_FAQS)
      expect(html).toContain(answer.replaceAll("'", "&#x27;"));
  });
});
