import type { Metadata } from "next";
import { getTranslations, setRequestLocale } from "next-intl/server";

import { EffectMarketingAutomateBranch } from "@/components/effect/EffectMarketingBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import { getTranslatedCombos } from "@/features/integrations/data/getTranslatedCombo";
import { localizePath } from "@/i18n/config";
import {
  HUB_PAGE_SIZE,
  hubPageCount,
  hubPageHref,
  hubPageSlice,
} from "@/lib/hubPagination";

import { AutomateHub } from "./Hub";
import { automateHubMetadata } from "./metadata";

interface PageProps {
  readonly params: Promise<{
    readonly locale: string;
  }>;
  readonly searchParams: Promise<{ effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export async function generateMetadata({
  params,
}: PageProps): Promise<Metadata> {
  const { locale } = await params;
  return automateHubMetadata(locale);
}

export default async function AutomateHubPage({
  params,
  searchParams,
}: PageProps) {
  const { locale } = await params;
  const { effect } = await searchParams;

  if (effect === "1" && EFFECT_UI_ENABLED) {
    setRequestLocale(locale);
    const [t, tCommon, allCombos] = await Promise.all([
      getTranslations({ locale, namespace: "automate" }),
      getTranslations({ locale, namespace: "common" }),
      getTranslatedCombos(locale),
    ]);

    // The hub's letter order, so each page is the same contiguous chunk of the
    // list the React branch shows.
    const byLetter: Record<string, typeof allCombos> = {};
    for (const combo of allCombos) {
      const letter = combo.toolA[0].toUpperCase();
      if (!byLetter[letter]) byLetter[letter] = [];
      byLetter[letter].push(combo);
    }
    const letters = Object.keys(byLetter).sort((a, b) => a.localeCompare(b));
    const orderedCombos = letters.flatMap((letter) => byLetter[letter]);

    const totalPages = hubPageCount(orderedCombos.length);
    const page = 1;
    const pageCombos = hubPageSlice(orderedCombos, page);

    const letterPages = new Map<string, number>();
    for (const [index, combo] of orderedCombos.entries()) {
      const letter = combo.toolA[0].toUpperCase();
      if (!letterPages.has(letter)) {
        letterPages.set(letter, Math.floor(index / HUB_PAGE_SIZE) + 1);
      }
    }

    const grouped: Record<string, typeof allCombos> = {};
    for (const combo of pageCombos) {
      const letter = combo.toolA[0].toUpperCase();
      if (!grouped[letter]) grouped[letter] = [];
      grouped[letter].push(combo);
    }
    const pageLetters = Object.keys(grouped).sort((a, b) => a.localeCompare(b));

    return (
      <EffectMarketingAutomateBranch
        apiBaseUrl={API_BASE_URL}
        content={{
          heading: t("hub_title"),
          subtitle: t("hub_subtitle"),
          countLabel: t("combos_count", { count: allCombos.length }),
          letters: letters.map((letter) => {
            const targetPage = letterPages.get(letter) ?? 1;
            return {
              letter,
              href:
                targetPage === page
                  ? `#letter-${letter}`
                  : `${localizePath(hubPageHref("/automate", targetPage), locale)}#letter-${letter}`,
            };
          }),
          groups: pageLetters.map((letter) => ({
            letter,
            combos: grouped[letter].map((combo) => ({
              slug: combo.slug,
              toolA: combo.toolA,
              toolASlug: combo.toolASlug,
              toolB: combo.toolB,
              toolBSlug: combo.toolBSlug,
              tagline: combo.tagline,
            })),
          })),
          page,
          totalPages,
          cta: {
            heading: t("dont_see_your_combo"),
            description: t("dont_see_your_combo_desc"),
            label: tCommon("browse_marketplace"),
            href: "/marketplace",
          },
          hrefPrefix: localizePath("", locale).replace(/\/$/, ""),
        }}
      />
    );
  }

  return <AutomateHub locale={locale} page={1} />;
}
