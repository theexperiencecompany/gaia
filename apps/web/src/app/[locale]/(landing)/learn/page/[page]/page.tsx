import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";

import { EffectMarketingLearnBranch } from "@/components/effect/EffectMarketingBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import { getAllTranslatedGlossaryTerms } from "@/features/glossary/data/getTranslatedGlossary";
import { glossaryCategoryGroups } from "@/features/glossary/data/glossaryCategories";
import { getAllGlossaryTerms } from "@/features/glossary/data/glossaryData";
import { localizePath } from "@/i18n/config";
import { hubPageCount, hubPageSlice } from "@/lib/hubPagination";
import { LearnHub } from "../../Hub";
import { glossaryHubMetadata } from "../../metadata";

interface PageProps {
  readonly params: Promise<{
    readonly locale: string;
    readonly page: string;
  }>;
  readonly searchParams: Promise<{ effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export async function generateStaticParams() {
  const terms = await getAllGlossaryTerms();
  return Array.from({ length: hubPageCount(terms.length) - 1 }, (_, index) => ({
    page: String(index + 2),
  }));
}

export const dynamicParams = false;

export async function generateMetadata({
  params,
}: PageProps): Promise<Metadata> {
  const { locale } = await params;
  return glossaryHubMetadata(locale);
}

export default async function LearnHubPage({
  params,
  searchParams,
}: PageProps) {
  const { locale, page } = await params;
  const pageNumber = Number.parseInt(page, 10);
  const terms = await getAllGlossaryTerms();
  if (!/^\d+$/.test(page) || pageNumber < 2) notFound();
  if (pageNumber > hubPageCount(terms.length)) notFound();

  const { effect } = await searchParams;

  if (effect === "1" && EFFECT_UI_ENABLED) {
    setRequestLocale(locale);
    const [t, allTerms] = await Promise.all([
      getTranslations({ locale, namespace: "glossary" }),
      getAllTranslatedGlossaryTerms(locale),
    ]);

    const groups = glossaryCategoryGroups(allTerms, (key) => t(key));
    const orderedTerms = groups.flatMap((group) => group.items);
    const totalPages = hubPageCount(orderedTerms.length);
    const currentPage = Math.min(Math.max(pageNumber, 1), totalPages);
    const pageTerms = hubPageSlice(orderedTerms, currentPage);

    return (
      <EffectMarketingLearnBranch
        apiBaseUrl={API_BASE_URL}
        content={{
          heading: t("hub_title"),
          subtitle: t("hub_subtitle"),
          categories: groups.map((group) => ({
            key: group.slug,
            label: group.label,
          })),
          terms: pageTerms.map((term) => ({
            slug: term.slug,
            term: term.term,
            definition: term.definition,
            category: term.category,
          })),
          page: currentPage,
          totalPages,
          hrefPrefix: localizePath("", locale).replace(/\/$/, ""),
        }}
      />
    );
  }

  return <LearnHub locale={locale} page={pageNumber} />;
}
