import type { ComparePageProps } from "@heygaia/effect-ui/pages/marketing/ComparePage";
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";

import { EffectMarketingCompareBranch } from "@/components/effect/EffectMarketingBranch";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import {
  CATEGORY_ORDER,
  COMPARISON_CATEGORIES,
} from "@/features/comparisons/data/categories";
import { getAllComparisons } from "@/features/comparisons/data/comparisonsData";
import { getTranslatedComparisons } from "@/features/comparisons/data/getTranslatedComparison";
import { hubPageCount, hubPageSlice } from "@/lib/hubPagination";
import {
  generateBreadcrumbSchema,
  generateItemListSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";

import { ComparisonsHub } from "../../Hub";
import { comparisonsHubMetadata } from "../../metadata";

interface PageProps {
  readonly params: Promise<{
    readonly locale: string;
    readonly page: string;
  }>;
  readonly searchParams: Promise<{ effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export async function generateStaticParams() {
  const comparisons = await getAllComparisons();
  return Array.from(
    { length: hubPageCount(comparisons.length) - 1 },
    (_, index) => ({ page: String(index + 2) }),
  );
}

export const dynamicParams = false;

export async function generateMetadata({
  params,
}: PageProps): Promise<Metadata> {
  const { locale } = await params;
  return comparisonsHubMetadata(locale);
}

/** The hub's grouping and paging, for the page the route asked for. */
function pageContent(
  translations: Awaited<ReturnType<typeof getTranslations>>,
  comparisons: Awaited<ReturnType<typeof getTranslatedComparisons>>,
  page: number,
): ComparePageProps {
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
  const pageComparisons = hubPageSlice(ordered, page);

  const grouped: Record<string, typeof comparisons> = {};
  for (const comparison of pageComparisons) {
    const category = COMPARISON_CATEGORIES[comparison.slug] ?? "Other";
    grouped[category] = [...(grouped[category] ?? []), comparison];
  }

  return {
    heading: translations("hub_title"),
    subtitle: translations("hub_subtitle"),
    page,
    totalPages: hubPageCount(ordered.length),
    groups: allCategories
      .filter((category) => grouped[category])
      .map((category) => ({
        category,
        comparisons: grouped[category].map((comparison) => ({
          slug: comparison.slug,
          name: comparison.name,
          title: translations("gaia_vs", { name: comparison.name }),
          tagline: comparison.tagline,
          description: comparison.description,
          domain: comparison.domain,
        })),
      })),
  };
}

export default async function ComparisonsHubPage({
  params,
  searchParams,
}: PageProps) {
  const { locale, page } = await params;
  const { effect } = await searchParams;
  const pageNumber = Number.parseInt(page, 10);
  const comparisons = await getAllComparisons();
  if (!/^\d+$/.test(page) || pageNumber < 2) notFound();
  if (pageNumber > hubPageCount(comparisons.length)) notFound();

  if (effect === "1" && EFFECT_UI_ENABLED) {
    setRequestLocale(locale);
    const [t, translated] = await Promise.all([
      getTranslations({ locale, namespace: "comparisons" }),
      getTranslatedComparisons(locale),
    ]);
    const breadcrumbs = [
      { name: "Home", url: siteConfig.url },
      { name: t("breadcrumb"), url: `${siteConfig.url}/compare` },
    ];
    return (
      <>
        <JsonLd
          data={[
            generateWebPageSchema(
              t("hub_title"),
              t("hub_subtitle"),
              `${siteConfig.url}/compare`,
              breadcrumbs,
            ),
            generateBreadcrumbSchema(breadcrumbs),
            generateItemListSchema(
              translated.map((comparison) => ({
                name: t("gaia_vs", { name: comparison.name }),
                url: `${siteConfig.url}/compare/${comparison.slug}`,
              })),
            ),
          ]}
        />
        <EffectMarketingCompareBranch
          apiBaseUrl={API_BASE_URL}
          content={pageContent(t, translated, pageNumber)}
        />
      </>
    );
  }

  return <ComparisonsHub locale={locale} page={pageNumber} />;
}
