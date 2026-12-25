import { surfaceVariants } from "@shared/cards/surface";
import { PageGaia } from "@/components/shared/PageGaia";
import "../../../../styles/content.css";
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import DocsGuidesSection from "@/components/seo/DocsGuidesSection";
import FAQAccordion from "@/components/seo/FAQAccordion";
import JsonLd from "@/components/seo/JsonLd";
import { LinkCard } from "@/components/seo/LinkCard";
import { PageBreadcrumbs } from "@/components/seo/PageBreadcrumbs";
import { ProseParagraphs } from "@/components/seo/ProseParagraphs";
import { RelatedAutomationsGrid } from "@/components/seo/RelatedAutomationsGrid";
import { RelatedComparisonsGrid } from "@/components/seo/RelatedComparisonsGrid";
import { getTranslatedGlossaryTerm } from "@/features/glossary/data/getTranslatedGlossary";
import {
  glossaryCategoryGroups,
  glossaryCategoryPath,
} from "@/features/glossary/data/glossaryCategories";
import {
  getAllGlossaryTermSlugs,
  getAllGlossaryTerms,
  isComparedProduct,
} from "@/features/glossary/data/glossaryData";
import { getGuide } from "@/features/guides/data/guidesData";
import { getTranslatedCombo } from "@/features/integrations/data/getTranslatedCombo";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import { localizePath } from "@/i18n/config";
import { generateLocalizedPageMetadata } from "@/i18n/getAlternates";
import { LEARN_DOCS_LINKS } from "@/lib/docs-links";
import { hubPageHref, hubPageOf } from "@/lib/hubPagination";
import { prerenderedMarketingParams } from "@/lib/selfhost";
import {
  generateBreadcrumbSchema,
  generateDefinedTermSchema,
  generateFAQSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";

interface PageProps {
  readonly params: Promise<{
    readonly locale: string;
    readonly term: string;
  }>;
}

async function allStaticParams() {
  const slugs = await getAllGlossaryTermSlugs();
  return slugs.map((term) => ({ term }));
}

export function generateStaticParams() {
  return prerenderedMarketingParams(allStaticParams);
}

export const dynamicParams = false;

export async function generateMetadata({
  params,
}: PageProps): Promise<Metadata> {
  const { locale, term } = await params;
  const data = await getTranslatedGlossaryTerm(term);

  if (!data) {
    return { title: "Term Not Found" };
  }

  return generateLocalizedPageMetadata({
    title: data.metaTitle,
    description: data.metaDescription,
    path: `/learn/${term}`,
    card: { title: data.term, pose: "research" },
    markdown: true,
    keywords: data.keywords,
    locale,
  });
}

export default async function GlossaryTermPage({ params }: PageProps) {
  const { locale, term } = await params;
  setRequestLocale(locale);
  const [t, tGlossary, data, glossary] = await Promise.all([
    getTranslations(),
    getTranslations({ locale, namespace: "glossary" }),
    getTranslatedGlossaryTerm(term),
    getAllGlossaryTerms(),
  ]);

  if (!data) {
    notFound();
  }

  const categories = glossaryCategoryGroups(glossary, tGlossary);
  const category = categories.find((group) => group.slug === data.category);
  if (!category) {
    throw new Error(
      `glossary term ${term} has category ${data.category}, which the /learn hub does not list`,
    );
  }
  const categoryPath = glossaryCategoryPath(category.slug);
  const hubIndex = categories
    .flatMap((group) => group.items)
    .findIndex((entry) => entry.slug === term);
  const hubHref = `${hubPageHref("/learn", hubPageOf(hubIndex))}#${category.slug}`;

  const termPath = `/learn/${term}`;
  const breadcrumbs = [
    { name: "Home", url: siteConfig.url },
    { name: "Glossary", url: localizePath("/learn", locale) },
    { name: category.label, url: localizePath(categoryPath, locale) },
    { name: data.term, url: localizePath(termPath, locale) },
  ];

  const webPageSchema = generateWebPageSchema(
    data.metaTitle,
    data.metaDescription,
    `${siteConfig.url}${localizePath(termPath, locale)}`,
    breadcrumbs,
  );

  const breadcrumbSchema = generateBreadcrumbSchema(breadcrumbs);

  const faqSchema = generateFAQSchema(data.faqs);

  const definedTermSchema = generateDefinedTermSchema({
    term: data.term,
    definition: data.definition,
    path: termPath,
    locale,
  });

  const docsGuides = LEARN_DOCS_LINKS[term] ?? [];
  const isProduct = isComparedProduct(data);

  const [relatedTerms, relatedAutomations, relatedGuide] = await Promise.all([
    Promise.all(
      data.relatedTerms.map((slug) => getTranslatedGlossaryTerm(slug)),
    ).then((results) =>
      results.filter(
        (glossaryTerm): glossaryTerm is NonNullable<typeof glossaryTerm> =>
          glossaryTerm !== undefined,
      ),
    ),
    Promise.all(
      (data.relatedAutomations ?? []).map((slug) => getTranslatedCombo(slug)),
    ).then((results) =>
      results.filter(
        (combo): combo is NonNullable<typeof combo> => combo !== undefined,
      ),
    ),
    data.relatedGuide ? getGuide(data.relatedGuide) : undefined,
  ]);

  return (
    <>
      <JsonLd
        data={[webPageSchema, breadcrumbSchema, faqSchema, definedTermSchema]}
      />

      <article className="mx-auto max-w-4xl px-6 pt-36 pb-24">
        <PageBreadcrumbs
          className="mb-8"
          items={[
            { label: t("common.home"), href: "/" },
            { label: t("glossary.breadcrumb"), href: "/learn" },
            { label: category.label, href: categoryPath },
            { label: data.term },
          ]}
        />

        {/* Definition Hero */}
        <header className="mb-16">
          <PageGaia pose="research" isLeft />
          <h1 className="title-page mb-6">{data.term}</h1>
          <div
            className={surfaceVariants({
              size: "lg",
              className: "rounded-4xl",
            })}
          >
            <p className="text-xl leading-relaxed text-ink">
              {data.definition}
            </p>
          </div>
        </header>

        {/* Extended Description */}
        <section className="mb-16">
          <h2 className="title-section mb-4">
            {t("glossary.understanding")} {data.term}
          </h2>
          <ProseParagraphs
            text={data.extendedDescription}
            className="text-lg leading-relaxed text-ink-body"
          />
        </section>

        {/* How GAIA uses it, or how GAIA compares when the term is a rival product */}
        <section
          className={surfaceVariants({
            size: "lg",
            className: "rounded-4xl mb-16",
          })}
        >
          <h2 className="title-part mb-4">
            {isProduct
              ? t("glossary.gaia_vs", { name: data.term })
              : `${t("glossary.how_gaia_uses")} ${data.term}`}
          </h2>
          <ProseParagraphs
            text={data.howGaiaUsesIt}
            className="text-lg leading-relaxed text-ink-body"
          />
          {relatedGuide && data.relatedGuide && (
            <div className="mt-6">
              <LinkCard
                href={`/${data.relatedGuide}`}
                title={relatedGuide.heading}
                description={relatedGuide.metaDescription}
              />
            </div>
          )}
        </section>

        {/* Related Terms */}
        {relatedTerms.length > 0 && (
          <section className="mb-16">
            <h2 className="title-section mb-6">
              {t("glossary.related_concepts")}
            </h2>
            <div className="grid gap-4 sm:grid-cols-2">
              {relatedTerms.map((related) => (
                <LinkCard
                  key={related.slug}
                  href={`/learn/${related.slug}`}
                  title={related.term}
                  description={related.definition}
                  clamp
                />
              ))}
            </div>
          </section>
        )}

        {/* FAQ */}
        <section className="mb-16">
          <h2 className="title-section mb-6">{t("common.faq")}</h2>
          <FAQAccordion faqs={data.faqs} />
        </section>

        <RelatedComparisonsGrid
          heading={
            isProduct
              ? t("glossary.compare_alternatives")
              : t("glossary.tools_that_use", { term: data.term })
          }
          slugs={data.relatedComparisons ?? []}
        />

        <RelatedAutomationsGrid
          heading={t("common.related_automations")}
          combos={relatedAutomations}
        />

        <DocsGuidesSection
          heading={t("common.docs_guides")}
          guides={docsGuides}
        />

        {/* Explore More */}
        <section className="mb-16">
          <h2 className="title-section mb-6">{t("common.explore_more")}</h2>
          <div className="grid gap-4 sm:grid-cols-3">
            <LinkCard
              href={hubHref}
              title={t("glossary.hub_title")}
              description={t("glossary.hub_subtitle")}
              clamp
            />
            <LinkCard
              href="/compare"
              title={t("glossary.compare_alternatives")}
              description={t("glossary.compare_alternatives_desc")}
            />
            <LinkCard
              href="/for"
              title={t("glossary.gaia_for_role")}
              description={t("glossary.gaia_for_role_desc")}
            />
          </div>
        </section>
      </article>

      <FinalSection />
    </>
  );
}
