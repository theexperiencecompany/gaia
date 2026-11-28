import type { Metadata } from "next";
import { getTranslations, setRequestLocale } from "next-intl/server";

import { EffectMarketingCompareBranch } from "@/components/effect/EffectMarketingBranch";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import {
  CATEGORY_ORDER,
  COMPARISON_CATEGORIES,
} from "@/features/comparisons/data/categories";
import { getTranslatedComparisons } from "@/features/comparisons/data/getTranslatedComparison";
import { hubPageCount, hubPageSlice } from "@/lib/hubPagination";
import {
  generateBreadcrumbSchema,
  generateItemListSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";

import { ComparisonsHub } from "./Hub";
import { comparisonsHubMetadata } from "./metadata";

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
  return comparisonsHubMetadata(locale);
}

export default async function ComparisonsHubPage({
  params,
  searchParams,
}: PageProps) {
  const { locale } = await params;
  const { effect } = await searchParams;

  if (effect === "1" && EFFECT_UI_ENABLED) {
    setRequestLocale(locale);
    const [t, comparisons] = await Promise.all([
      getTranslations({ locale, namespace: "comparisons" }),
      getTranslatedComparisons(locale),
    ]);

    const byCategory: Record<string, typeof comparisons> = {};
    for (const comparison of comparisons) {
      const category = COMPARISON_CATEGORIES[comparison.slug] ?? "Other";
      byCategory[category] = [...(byCategory[category] ?? []), comparison];
    }

    const allCategories = [
      ...CATEGORY_ORDER.filter((category) => byCategory[category]),
      ...(byCategory.Other ? ["Other"] : []),
    ];
    const ordered = allCategories.flatMap((category) => byCategory[category]);
    const totalPages = hubPageCount(ordered.length);
    const page = 1;
    const pageComparisons = hubPageSlice(ordered, page);

    const grouped: Record<string, typeof comparisons> = {};
    for (const comparison of pageComparisons) {
      const category = COMPARISON_CATEGORIES[comparison.slug] ?? "Other";
      grouped[category] = [...(grouped[category] ?? []), comparison];
    }

    const webPageSchema = generateWebPageSchema(
      t("hub_title"),
      t("hub_subtitle"),
      `${siteConfig.url}/compare`,
      [
        { name: "Home", url: siteConfig.url },
        { name: t("breadcrumb"), url: `${siteConfig.url}/compare` },
      ],
    );
    const breadcrumbSchema = generateBreadcrumbSchema([
      { name: "Home", url: siteConfig.url },
      { name: t("breadcrumb"), url: `${siteConfig.url}/compare` },
    ]);
    const itemListSchema = generateItemListSchema(
      comparisons.map((comparison) => ({
        name: t("gaia_vs", { name: comparison.name }),
        url: `${siteConfig.url}/compare/${comparison.slug}`,
      })),
    );

    return (
      <>
        <JsonLd data={[webPageSchema, breadcrumbSchema, itemListSchema]} />
        <EffectMarketingCompareBranch
          apiBaseUrl={API_BASE_URL}
          content={{
            heading: t("hub_title"),
            subtitle: t("hub_subtitle"),
            page,
            totalPages,
            groups: allCategories
              .filter((category) => grouped[category])
              .map((category) => ({
                category,
                comparisons: grouped[category].map((comparison) => ({
                  slug: comparison.slug,
                  name: comparison.name,
                  title: t("gaia_vs", { name: comparison.name }),
                  tagline: comparison.tagline,
                  description: comparison.description,
                  domain: comparison.domain,
                })),
              })),
          }}
        />
      </>
    );
  }

  return <ComparisonsHub locale={locale} page={1} />;
}
