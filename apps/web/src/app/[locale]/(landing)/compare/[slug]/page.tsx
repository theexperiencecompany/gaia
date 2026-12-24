import { surfaceVariants } from "@shared/cards/surface";
import "../../../../styles/content.css";
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { BrandIcon } from "@/components/seo/BrandIcon";
import DocsGuidesSection from "@/components/seo/DocsGuidesSection";
import FAQAccordion from "@/components/seo/FAQAccordion";
import { GaiaVsTable } from "@/components/seo/GaiaVsTable";
import JsonLd from "@/components/seo/JsonLd";
import { PageBreadcrumbs } from "@/components/seo/PageBreadcrumbs";
import { ProseParagraphs } from "@/components/seo/ProseParagraphs";
import { SiteLink } from "@/components/seo/SiteLink";
import { VersusLogos } from "@/components/seo/VersusLogos";
import { getTranslatedAlternative } from "@/features/alternatives/data/getTranslatedAlternative";
import {
  comparisonCategoryGroups,
  comparisonCategoryOf,
} from "@/features/comparisons/data/comparisonCategories";
import { getAllComparisonSlugs } from "@/features/comparisons/data/comparisonsData";
import {
  getTranslatedComparison,
  getTranslatedComparisons,
} from "@/features/comparisons/data/getTranslatedComparison";
import { getMarketplacePath } from "@/features/integrations/lib/serverMarketplaceApi";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import { getTranslatedPersona } from "@/features/personas/data/getTranslatedPersona";
import { generateLocalizedPageMetadata } from "@/i18n/getAlternates";
import { isRedirectedPath } from "@/lib/canonicalLinks";
import { COMPARE_DOCS_LINKS } from "@/lib/docs-links";
import { hubPageHref, hubPageOf } from "@/lib/hubPagination";
import { relatedInGroup } from "@/lib/relatedInGroup";
import { prerenderedMarketingParams } from "@/lib/selfhost";
import {
  generateBreadcrumbSchema,
  generateFAQSchema,
  generateProductSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";
import {
  CompareExploreMore,
  CompareRelatedSections,
} from "./CompareLinkSections";

interface PageProps {
  readonly params: Promise<{
    readonly locale: string;
    readonly slug: string;
  }>;
}

async function allStaticParams() {
  const slugs = await getAllComparisonSlugs();
  return slugs.map((slug) => ({ slug }));
}

export function generateStaticParams() {
  return prerenderedMarketingParams(allStaticParams);
}

export const dynamicParams = false;

export async function generateMetadata({
  params,
}: PageProps): Promise<Metadata> {
  const { locale, slug } = await params;
  const data = await getTranslatedComparison(slug);

  if (!data) {
    return { title: "Comparison Not Found" };
  }

  return generateLocalizedPageMetadata({
    title: data.metaTitle,
    description: data.metaDescription,
    path: `/compare/${slug}`,
    markdown: true,
    keywords: data.keywords,
    locale,
  });
}

export default async function ComparisonPage({ params }: PageProps) {
  const { locale, slug } = await params;
  setRequestLocale(locale);
  const [t, data, alternativeData, allComparisons] = await Promise.all([
    getTranslations(),
    getTranslatedComparison(slug),
    getTranslatedAlternative(slug),
    getTranslatedComparisons(),
  ]);

  if (!data) {
    notFound();
  }

  const hasAlternativePage =
    alternativeData !== undefined &&
    !isRedirectedPath(`/alternative-to/${slug}`);

  const categories = comparisonCategoryGroups(allComparisons, (key) =>
    t(`comparisons.${key}`),
  );
  const currentCategory = categories.find((group) =>
    group.items.some((comparison) => comparison.slug === slug),
  );
  if (!currentCategory) {
    throw new Error(`comparison ${slug} is missing from the /compare hub`);
  }
  const hubIndex = categories
    .flatMap((group) => group.items)
    .findIndex((comparison) => comparison.slug === slug);
  const hubHref = `${hubPageHref("/compare", hubPageOf(hubIndex))}#${currentCategory.slug}`;
  const relatedComparisons = relatedInGroup(
    allComparisons,
    slug,
    comparisonCategoryOf,
  );

  const relatedPersonaData = (
    await Promise.all(
      (data.relatedPersonas ?? []).map((personaSlug) =>
        getTranslatedPersona(personaSlug),
      ),
    )
  ).filter((p): p is NonNullable<typeof p> => p !== undefined);

  const docsGuides = COMPARE_DOCS_LINKS[slug] ?? [];

  const webPageSchema = generateWebPageSchema(
    data.metaTitle,
    data.metaDescription,
    `${siteConfig.url}/compare/${slug}`,
    [
      { name: "Home", url: siteConfig.url },
      { name: "Comparisons", url: `${siteConfig.url}/compare` },
      {
        name: `GAIA vs ${data.name}`,
        url: `${siteConfig.url}/compare/${slug}`,
      },
    ],
  );

  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    { name: "Comparisons", url: `${siteConfig.url}/compare` },
    {
      name: `GAIA vs ${data.name}`,
      url: `${siteConfig.url}/compare/${slug}`,
    },
  ]);

  const faqSchema = generateFAQSchema(data.faqs);
  const productSchema = generateProductSchema();

  // "Connect {name}" CTA only where the marketplace slug verifiably exists.
  const marketplacePath = await getMarketplacePath(slug);

  return (
    <>
      <JsonLd
        data={[webPageSchema, breadcrumbSchema, faqSchema, productSchema]}
      />

      <article className="mx-auto max-w-4xl px-6 pt-36 pb-24">
        <PageBreadcrumbs
          className="mb-8"
          items={[
            { label: t("common.home"), href: "/" },
            { label: t("comparisons.breadcrumb"), href: "/compare" },
            { label: t("comparisons.gaia_vs", { name: data.name }) },
          ]}
        />

        {/* Hero */}
        <header className="mb-16">
          <div className="mb-5">
            <VersusLogos
              name={data.name}
              slug={data.slug}
              loading="eager"
              size="lg"
            />
          </div>
          <h1 className="mb-4 font-serif text-5xl font-normal text-ink-strong md:text-6xl">
            {t("comparisons.gaia_vs", { name: data.name })}
          </h1>
          <p className="text-xl leading-relaxed text-ink-muted">
            {data.description}
          </p>
        </header>

        {/* Introduction */}
        <section className="mb-16">
          <ProseParagraphs
            text={data.intro}
            className="text-lg leading-relaxed text-ink-body"
          />
        </section>

        {/* Comparison Table */}
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-ink-strong">
            {t("comparisons.feature_comparison")}
          </h2>
          <GaiaVsTable
            competitor={{ name: data.name, slug: data.slug }}
            featureLabel={t("comparisons.feature_column")}
            gaiaLabel={t("comparisons.gaia_column")}
            rows={data.rows}
          />
        </section>

        {/* Advantages */}
        <div className="mb-16 grid gap-8 md:grid-cols-2">
          <section>
            <h2 className="mb-4 text-2xl font-semibold text-success">
              {t("comparisons.why_choose_gaia")}
            </h2>
            <ul className="space-y-3">
              {data.gaiaAdvantages.map((advantage) => (
                <li
                  key={advantage}
                  className="flex items-start gap-3 text-ink-body"
                >
                  <span className="mt-1 text-success">+</span>
                  <span>{advantage}</span>
                </li>
              ))}
            </ul>
          </section>
          <section>
            <h2 className="mb-4 text-2xl font-semibold text-ink-muted">
              {t("comparisons.where_excels", { name: data.name })}
            </h2>
            <ul className="space-y-3">
              {data.competitorAdvantages.map((advantage) => (
                <li
                  key={advantage}
                  className="flex items-start gap-3 text-ink-muted"
                >
                  <span className="mt-1">+</span>
                  <span>{advantage}</span>
                </li>
              ))}
            </ul>
          </section>
        </div>

        {/* Verdict */}
        <section
          className={surfaceVariants({ size: "lg", className: "mb-16" })}
        >
          <h2 className="mb-4 text-2xl font-semibold text-ink-strong">
            {t("comparisons.the_verdict")}
          </h2>
          <ProseParagraphs
            text={data.verdict}
            className="text-lg leading-relaxed text-ink-body"
          />
        </section>

        {/* Connect CTA: only rendered when the marketplace page exists */}
        {marketplacePath && (
          <section
            className={surfaceVariants({ size: "lg", className: "mb-16" })}
          >
            <h2 className="mb-3 flex items-center gap-2.5 text-2xl font-semibold text-ink-strong">
              <BrandIcon
                name={data.name}
                slug={data.slug}
                size={22}
                decorative
              />
              <span>Connect {data.name} to GAIA</span>
            </h2>
            <p className="mb-6 leading-relaxed text-ink-muted">
              Use {data.name} with your AI assistant: connect it in under two
              minutes, then automate {data.name} workflows in plain English.
            </p>
            <SiteLink
              href={marketplacePath}
              className="inline-flex items-center rounded-full bg-accent px-6 py-3 text-sm font-medium text-on-bright transition-opacity hover:opacity-90"
            >
              Connect {data.name}
            </SiteLink>
          </section>
        )}

        {/* FAQ */}
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-ink-strong">
            {t("common.faq")}
          </h2>
          <FAQAccordion faqs={data.faqs} />
        </section>

        <CompareRelatedSections
          name={data.name}
          alternativeHref={
            hasAlternativePage ? `/alternative-to/${slug}` : null
          }
          category={currentCategory}
          hubHref={hubHref}
          relatedComparisons={relatedComparisons}
          relatedPersonas={relatedPersonaData}
          t={t}
        />

        <DocsGuidesSection
          heading={t("common.docs_guides")}
          guides={docsGuides}
        />

        <CompareExploreMore name={data.name} hubHref={hubHref} t={t} />
      </article>
      <FinalSection />
    </>
  );
}
