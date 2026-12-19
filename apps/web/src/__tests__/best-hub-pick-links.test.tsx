/**
 * Regression: /best-ai-executive-assistant linked /alternative-to/superhuman,
 * which 308s to /compare/superhuman. The pick links must resolve consolidated pages.
 */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { BestHubPick } from "@/components/seo/BestHubClosing";
import type { BestHubConfig } from "@/components/seo/bestAssistantHubConfig";
import { CONFIG as BEST_AI_ASSISTANT } from "@/features/landing/data/bestAssistants/best-ai-assistant";
import { CONFIG as BEST_AI_CALENDAR_ASSISTANT } from "@/features/landing/data/bestAssistants/best-ai-calendar-assistant";
import { CONFIG as BEST_AI_EMAIL_ASSISTANT } from "@/features/landing/data/bestAssistants/best-ai-email-assistant";
import { CONFIG as BEST_AI_EXECUTIVE_ASSISTANT } from "@/features/landing/data/bestAssistants/best-ai-executive-assistant";
import { canonicalHref } from "@/lib/canonicalLinks";

const PICK: Pick<BestHubConfig, "pickBody" | "pickLinks"> = {
  pickBody: "GAIA",
  pickLinks: [
    { href: "/compare/sunsama", label: "Compare" },
    { href: "/alternative-to/superhuman", label: "Alternative" },
  ],
};

const HUBS = [
  BEST_AI_ASSISTANT,
  BEST_AI_CALENDAR_ASSISTANT,
  BEST_AI_EMAIL_ASSISTANT,
  BEST_AI_EXECUTIVE_ASSISTANT,
];

describe("best hub pick links", () => {
  it("links the final URL of a consolidated page, never its redirect", () => {
    const html = renderToStaticMarkup(
      <BestHubPick config={PICK as BestHubConfig} />,
    );
    const hrefs = [...html.matchAll(/href="([^"]+)"/g)].map((m) => m[1]);
    expect(hrefs).toEqual(["/alternative-to/sunsama", "/compare/superhuman"]);
  });

  it.each(HUBS)("never links $pagePath's pick to one page twice", (hub) => {
    const hrefs = hub.pickLinks.map((link) => canonicalHref(link.href));
    expect(new Set(hrefs).size).toBe(hrefs.length);
  });
});
