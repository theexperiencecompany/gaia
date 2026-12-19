/** Sponsored placements are disclosed, tagged as paid links, and rendered inline on the two paid articles. */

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
  slug: "town",
  description: " is an AI work assistant with its own @town.com address.",
  href: "https://town.com",
};

describe("sponsored placements", () => {
  it("renders an inline mention and tags the outbound link as sponsored", () => {
    const html = renderToStaticMarkup(
      <SponsoredPlacement placement={PLACEMENT} />,
    );

    expect(html).toContain(">Sponsored:</span>");
    expect(html).toContain("Town");
    expect(html).toContain("is an AI work assistant");
    expect(html).not.toContain("<aside");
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

  it("ranks Town in the AI executive assistant table, list and cards, disclosed and tagged as paid", async () => {
    const page = BestAiExecutiveAssistantPage() as ReactElement<{
      readonly config: BestHubConfig;
    }>;
    const { sponsoredPick } = page.props.config;
    expect(sponsoredPick?.name).toBe("Town");

    const html = renderToStaticMarkup(
      <NextIntlClientProvider locale="en" messages={readMessages("en")}>
        {await BestAssistantHub({ config: page.props.config })}
      </NextIntlClientProvider>,
    );
    const tableRow = html.slice(
      html.indexOf("<table"),
      html.indexOf("</table>"),
    );
    expect(tableRow).toContain("Town");
    expect(tableRow).toContain(sponsoredPick?.bestFor);
    expect(tableRow).toContain("Sponsored");

    const list = html.slice(
      html.indexOf('<ol class="mb-10 space-y-2 text-zinc-400">'),
      html.indexOf("</ol>", html.indexOf('<ol class="mb-10')),
    );
    expect(list).toContain(`${sponsoredPick?.rank}.`);
    expect(list).toContain('href="#pick-town"');
    expect(list).toContain("Sponsored");

    const card = html.slice(html.indexOf('id="pick-town"'));
    expect(card).toContain(`#${sponsoredPick?.rank} of ${sponsoredPick?.rank}`);
    expect(card).toContain("@town.com");
    expect(card).toMatch(
      /<a[^>]*href="https:\/\/town\.com"[^>]*rel="sponsored noopener noreferrer"/,
    );
  });
});
