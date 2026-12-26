import { getTranslations, setRequestLocale } from "next-intl/server";
import { HubPagination } from "@/components/seo/HubPagination";
import { HubSectionHeader } from "@/components/seo/HubSectionHeader";
import JsonLd from "@/components/seo/JsonLd";
import { PageGaia } from "@/components/shared/PageGaia";
import { getAllTranslatedGlossaryTerms } from "@/features/glossary/data/getTranslatedGlossary";
import {
  glossaryCategoryGroups,
  glossaryCategoryPath,
} from "@/features/glossary/data/glossaryCategories";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import { hubPageCount, hubPageSlice } from "@/lib/hubPagination";
import {
  generateBreadcrumbSchema,
  generateItemListSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";
import { GlossaryTermGrid } from "./GlossaryTermGrid";

interface LearnHubProps {
  readonly locale: string;
  readonly page: number;
}

export async function LearnHub({ locale, page }: LearnHubProps) {
  setRequestLocale(locale);
  const [t, allTerms] = await Promise.all([
    getTranslations({ locale, namespace: "glossary" }),
    getAllTranslatedGlossaryTerms(locale),
  ]);

  const webPageSchema = generateWebPageSchema(
    t("hub_title"),
    t("hub_subtitle"),
    `${siteConfig.url}/learn`,
    [
      { name: "Home", url: siteConfig.url },
      {
        name: t("breadcrumb"),
        url: `${siteConfig.url}/learn`,
      },
    ],
  );

  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    { name: t("breadcrumb"), url: `${siteConfig.url}/learn` },
  ]);

  const itemListSchema = generateItemListSchema(
    allTerms.map((term) => ({
      name: term.term,
      url: `${siteConfig.url}/learn/${term.slug}`,
    })),
  );

  // Page through the hub's usual category order so each page is a contiguous
  // chunk of the list it has always shown.
  const categories = glossaryCategoryGroups(allTerms, t);
  const orderedTerms = categories.flatMap((category) => category.items);

  // Only the current page's terms are serialized: the full list is paged so
  // neither the HTML nor the RSC flight payload carries every card.
  const totalPages = hubPageCount(orderedTerms.length);
  const currentPage = Math.min(Math.max(page, 1), totalPages);
  const pageTerms = hubPageSlice(orderedTerms, currentPage);

  return (
    <>
      <JsonLd data={[webPageSchema, breadcrumbSchema, itemListSchema]} />

      <div className="mx-auto max-w-6xl px-6 pt-36 pb-24">
        <header className="mb-16 text-center">
          <PageGaia pose="reading" />
          <h1 className="title-page mb-4">{t("hub_title")}</h1>
          <p className="mx-auto max-w-2xl text-xl text-ink-muted">
            {t("hub_subtitle")}
          </p>
        </header>

        {categories.map((category) => {
          const terms = pageTerms.filter(
            (term) => term.category === category.slug,
          );
          if (terms.length === 0) return null;

          return (
            <section key={category.slug} id={category.slug} className="mb-20">
              <HubSectionHeader
                title={category.label}
                link={{
                  href: glossaryCategoryPath(category.slug),
                  label: t("all_category_terms", {
                    count: category.items.length,
                    category: category.label,
                  }),
                }}
              />
              <GlossaryTermGrid terms={terms} headingLevel="h3" />
            </section>
          );
        })}

        <HubPagination
          pathname="/learn"
          page={currentPage}
          totalPages={totalPages}
        />
      </div>

      <FinalSection />
    </>
  );
}
