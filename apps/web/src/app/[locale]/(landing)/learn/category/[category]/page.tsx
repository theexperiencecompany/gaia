import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { EffectMarketingLearnCategoryBranch } from "@/components/effect/EffectMarketingBranch";
import { CategoryHubPage } from "@/components/seo/CategoryHubPage";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import { getAllTranslatedGlossaryTerms } from "@/features/glossary/data/getTranslatedGlossary";
import {
  glossaryCategoryGroups,
  glossaryCategoryPath,
} from "@/features/glossary/data/glossaryCategories";
import { getAllGlossaryTerms } from "@/features/glossary/data/glossaryData";
import { localizePath } from "@/i18n/config";
import { generateLocalizedPageMetadata } from "@/i18n/getAlternates";
import { isTranslatedPath } from "@/i18n/translatedRoutes";
import { prerenderedMarketingParams } from "@/lib/selfhost";
import { siteConfig } from "@/lib/seo";
import { GlossaryTermGrid } from "../../GlossaryTermGrid";

interface PageProps {
  readonly params: Promise<{
    readonly locale: string;
    readonly category: string;
  }>;
  readonly searchParams: Promise<{ effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

/** The href `SiteLink`/`PageBreadcrumbs` would render for this locale. */
const localize = (href: string, locale: string) =>
  isTranslatedPath(href) ? localizePath(href, locale) : href;

export function generateStaticParams() {
  // Labels do not decide which categories exist, so the message key stands in for them.
  return prerenderedMarketingParams(async () =>
    glossaryCategoryGroups(await getAllGlossaryTerms(), (key) => key).map(
      (category) => ({ category: category.slug }),
    ),
  );
}

export const dynamicParams = false;

async function findCategory(slug: string, locale: string) {
  const [t, terms] = await Promise.all([
    getTranslations({ locale, namespace: "glossary" }),
    getAllTranslatedGlossaryTerms(locale),
  ]);
  return glossaryCategoryGroups(terms, t).find(
    (category) => category.slug === slug,
  );
}

export async function generateMetadata({
  params,
}: PageProps): Promise<Metadata> {
  const { locale, category: slug } = await params;
  const [t, category] = await Promise.all([
    getTranslations({ locale, namespace: "glossary" }),
    findCategory(slug, locale),
  ]);
  if (!category) return {};
  const values = { category: category.label, count: category.items.length };
  return generateLocalizedPageMetadata({
    title: t("category_meta_title", values),
    description: t("category_meta_description", values),
    path: glossaryCategoryPath(category.slug),
    keywords: [
      `${category.label} glossary`,
      `${category.label} terms`,
      "AI glossary",
    ],
    locale,
  });
}

export default async function GlossaryCategoryPage({
  params,
  searchParams,
}: PageProps) {
  const { locale, category: slug } = await params;
  setRequestLocale(locale);
  const [t, tCommon, category] = await Promise.all([
    getTranslations({ locale, namespace: "glossary" }),
    getTranslations({ locale, namespace: "common" }),
    findCategory(slug, locale),
  ]);
  if (!category) notFound();

  const { effect } = await searchParams;

  if (effect === "1" && EFFECT_UI_ENABLED) {
    const subtitle = t("category_page_subtitle", {
      category: category.label,
      count: category.items.length,
    });

    return (
      <EffectMarketingLearnCategoryBranch
        apiBaseUrl={API_BASE_URL}
        content={{
          breadcrumbs: [
            { label: tCommon("home"), href: localize("/", locale) },
            { label: t("breadcrumb"), href: localize("/learn", locale) },
            { label: category.label, href: null },
          ],
          title: category.label,
          subtitle,
          terms: category.items.map((term) => ({
            slug: term.slug,
            term: term.term,
            definition: term.definition,
          })),
          hrefPrefix: localizePath("", locale).replace(/\/$/, ""),
        }}
      />
    );
  }

  const pageUrl = `${siteConfig.url}${glossaryCategoryPath(category.slug)}`;
  const subtitle = t("category_page_subtitle", {
    category: category.label,
    count: category.items.length,
  });
  return (
    <CategoryHubPage
      title={category.label}
      breadcrumbLabel={category.label}
      subtitle={subtitle}
      pageUrl={pageUrl}
      homeLabel={tCommon("home")}
      hubLabel={t("breadcrumb")}
      hubHref="/learn"
      categoryLabel={category.label}
      items={category.items.map((term) => ({
        name: term.term,
        url: `${siteConfig.url}/learn/${term.slug}`,
      }))}
    >
      <GlossaryTermGrid terms={category.items} />
    </CategoryHubPage>
  );
}
