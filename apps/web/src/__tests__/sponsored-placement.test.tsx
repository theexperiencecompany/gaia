/** Sponsored placements are disclosed, tagged as paid links, and rendered on the two paid articles. */

import { NextIntlClientProvider } from "next-intl";
import type { ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import BestAiExecutiveAssistantPage from "@/app/[locale]/(landing)/best-ai-executive-assistant/page";
import BestAssistantHub from "@/components/seo/BestAssistantHub";
import type { BestHubConfig } from "@/components/seo/bestAssistantHubConfig";
import { SponsoredPlacement } from "@/components/seo/SponsoredPlacement";
import { getAlternative } from "@/features/alternatives/data/alternativesData";
import { getTranslatedAlternative } from "@/features/alternatives/data/getTranslatedAlternative";

import { readMessages } from "./helpers/nextIntlServer";

const PLACEMENT = {
  label: "Sponsored",
  name: "Town",
  tagline: "An AI work assistant with its own @town.com email address",
  description: "Town gives every user a named Townie.",
  href: "https://town.com",
  ctaLabel: "Visit town.com",
};

describe("sponsored placements", () => {
  it("labels the card and tags the outbound link as sponsored", () => {
    const html = renderToStaticMarkup(
      <SponsoredPlacement placement={PLACEMENT} />,
    );

    expect(html).toContain('aria-label="Sponsored"');
    expect(html).toContain(">Sponsored</p>");
    expect(html).toContain("Town");
    expect(html).toMatch(
      /<a[^>]*href="https:\/\/town\.com"[^>]*rel="sponsored noopener noreferrer"/,
    );
    expect(html).toContain('target="_blank"');
  });

  it("ships on the Motion alternative article in every locale", async () => {
    expect((await getAlternative("motion"))?.sponsoredPlacement).toMatchObject({
      name: "Town",
      href: "https://town.com",
    });

    for (const locale of ["es", "fr", "de", "ja", "ko", "pt-br"]) {
      const translated = await getTranslatedAlternative("motion", locale);
      expect(translated?.sponsoredPlacement, locale).toMatchObject({
        name: "Town",
        href: "https://town.com",
      });
      expect(translated?.sponsoredPlacement?.label, locale).not.toBe(
        "Sponsored",
      );
    }
  });

  it("ships on the AI executive assistant hub after the ranked picks", async () => {
    const page = BestAiExecutiveAssistantPage() as ReactElement<{
      readonly config: BestHubConfig;
    }>;
    expect(page.props.config.sponsoredPlacement?.name).toBe("Town");

    const html = renderToStaticMarkup(
      <NextIntlClientProvider locale="en" messages={readMessages("en")}>
        {await BestAssistantHub({ config: page.props.config })}
      </NextIntlClientProvider>,
    );
    const placementAt = html.indexOf('aria-label="Sponsored"');
    const runnersUpAt = html.indexOf("The 7 runners-up, in order");
    const faqAt = html.indexOf("Common questions");

    expect(placementAt).toBeGreaterThan(runnersUpAt);
    expect(placementAt).toBeLessThan(faqAt);
    expect(html).toContain('href="https://town.com"');
    expect(html).toContain('rel="sponsored noopener noreferrer"');
  });
});
