import type { CompareCategoryProps } from "@heygaia/effect-ui/pages/marketing/CompareCategoryPage";
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { EffectMarketingCompareCategoryBranch } from "@/components/effect/EffectListingBranch";
import { CategoryHubPage } from "@/components/seo/CategoryHubPage";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import {
  comparisonCategoryGroups,
  comparisonCategoryPath,
} from "@/features/comparisons/data/comparisonCategories";
import { getAllComparisons } from "@/features/comparisons/data/comparisonsData";
import { getTranslatedComparisons } from "@/features/comparisons/data/getTranslatedComparison";
import { localizePath } from "@/i18n/config";
import { generateLocalizedPageMetadata } from "@/i18n/getAlternates";
import { prerenderedMarketingParams } from "@/lib/selfhost";
import {
  generateBreadcrumbSchema,
  generateItemListSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";
import { ComparisonCardGrid } from "../../ComparisonCardGrid";

interface PageProps {
  readonly params: Promise<{
    readonly locale: string;
    readonly category: string;
  }>;
  readonly searchParams: Promise<{ effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export function generateStaticParams() {
  return prerenderedMarketingParams(async () =>
    comparisonCategoryGroups(await getAllComparisons()).map((category) => ({
      category: category.slug,
    })),
  );
}

export const dynamicParams = false;

async function findCategory(slug: string, locale?: string) {
  const categories = comparisonCategoryGroups(
    await getTranslatedComparisons(locale),
  );
  return categories.find((category) => category.slug === slug);
}

export async function generateMetadata({
  params,
}: PageProps): Promise<Metadata> {
  const { locale, category: slug } = await params;
  const [t, category] = await Promise.all([
    getTranslations({ locale, namespace: "comparisons" }),
    findCategory(slug, locale),
  ]);
  if (!category) return {};
  const values = { category: category.label, count: category.items.length };
  return generateLocalizedPageMetadata({
    title: t("category_meta_title", values),
    description: t("category_meta_description", values),
    path: comparisonCategoryPath(category.slug),
    keywords: [
      `${category.label} comparison`,
      `best ${category.label} tools`,
      "GAIA comparisons",
    ],
    locale,
  });
}

export default async function ComparisonCategoryPage({
  params,
  searchParams,
}: PageProps) {
  const { locale, category: slug } = await params;
  const { effect } = await searchParams;
  setRequestLocale(locale);
  const [t, tCommon, category] = await Promise.all([
    getTranslations({ locale, namespace: "comparisons" }),
    getTranslations({ locale, namespace: "common" }),
    findCategory(slug, locale),
  ]);
  if (!category) notFound();

  const pageUrl = `${siteConfig.url}${comparisonCategoryPath(category.slug)}`;
  const title = t("category_page_title", { category: category.label });
  const subtitle = t("category_page_subtitle", {
    category: category.label,
    count: category.items.length,
  });

  if (effect === "1" && EFFECT_UI_ENABLED) {
    const content: CompareCategoryProps = {
      title,
      subtitle,
      breadcrumbs: [
        {
          label: tCommon("home"),
          href: "/",
        },
        { label: t("breadcrumb"), href: localizePath("/compare", locale) },
        { label: category.label },
      ],
      comparisons: category.items.map((comparison) => ({
        slug: comparison.slug,
        name: comparison.name,
        title: t("gaia_vs", { name: comparison.name }),
        tagline: comparison.tagline,
        description: comparison.description,
        domain: comparison.domain,
      })),
    };

    return (
      <>
        <JsonLd
          data={[
            generateWebPageSchema(title, subtitle, pageUrl, [
              { name: "Home", url: siteConfig.url },
              {
                name: t("breadcrumb"),
                url: `${siteConfig.url}/compare`,
              },
              { name: title, url: pageUrl },
            ]),
            generateBreadcrumbSchema([
              { name: "Home", url: siteConfig.url },
              {
                name: t("breadcrumb"),
                url: `${siteConfig.url}/compare`,
              },
              { name: title, url: pageUrl },
            ]),
            generateItemListSchema(
              category.items.map((comparison) => ({
                name: t("gaia_vs", { name: comparison.name }),
                url: `${siteConfig.url}/compare/${comparison.slug}`,
              })),
            ),
          ]}
        />
        <EffectMarketingCompareCategoryBranch
          apiBaseUrl={API_BASE_URL}
          content={content}
        />
      </>
    );
  }

  return (
    <CategoryHubPage
      title={title}
      breadcrumbLabel={title}
      subtitle={subtitle}
      pageUrl={pageUrl}
      homeLabel={tCommon("home")}
      hubLabel={t("breadcrumb")}
      hubHref="/compare"
      categoryLabel={category.label}
      items={category.items.map((comparison) => ({
        name: t("gaia_vs", { name: comparison.name }),
        url: `${siteConfig.url}/compare/${comparison.slug}`,
      }))}
    >
      <ComparisonCardGrid
        comparisons={category.items}
        vsLabel={(name) => t("gaia_vs", { name })}
      />
    </CategoryHubPage>
  );
}
