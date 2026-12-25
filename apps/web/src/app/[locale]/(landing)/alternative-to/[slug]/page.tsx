import { surfaceVariants } from "@shared/cards/surface";
import { buttonVariants } from "@/components/shared/buttonVariants";
import "../../../../styles/content.css";
import { Tick02Icon } from "@icons";
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { BrandIcon } from "@/components/seo/BrandIcon";
import DocsGuidesSection from "@/components/seo/DocsGuidesSection";
import FAQAccordion from "@/components/seo/FAQAccordion";
import { GaiaVsTable } from "@/components/seo/GaiaVsTable";
import JsonLd from "@/components/seo/JsonLd";
import { LinkCard } from "@/components/seo/LinkCard";
import { PageBreadcrumbs } from "@/components/seo/PageBreadcrumbs";
import { PickCard } from "@/components/seo/PickCard";
import { ProseParagraphs } from "@/components/seo/ProseParagraphs";
import { SiteLink } from "@/components/seo/SiteLink";
import { VersusLogos } from "@/components/seo/VersusLogos";
import { getAllAlternativeSlugs } from "@/features/alternatives/data/alternativesData";
import {
  getTranslatedAlternative,
  getTranslatedAlternatives,
} from "@/features/alternatives/data/getTranslatedAlternative";
import { COMPARISON_CATEGORIES } from "@/features/comparisons/data/categories";
import {
  getTranslatedComparison,
  getTranslatedComparisons,
} from "@/features/comparisons/data/getTranslatedComparison";
import { getMarketplacePath } from "@/features/integrations/lib/serverMarketplaceApi";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import { generateLocalizedPageMetadata } from "@/i18n/getAlternates";
import { isRedirectedPath } from "@/lib/canonicalLinks";
import { ALTERNATIVE_DOCS_LINKS, type DocsGuideLink } from "@/lib/docs-links";
import { relatedInGroup } from "@/lib/relatedInGroup";
import { prerenderedMarketingParams } from "@/lib/selfhost";
import {
  generateBreadcrumbSchema,
  generateFAQSchema,
  generateHowToSchema,
  generateProductSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";
import { AlternativeRelatedLinks } from "./AlternativeRelatedLinks";

interface PageProps {
  readonly params: Promise<{
    readonly locale: string;
    readonly slug: string;
  }>;
}

async function allStaticParams() {
  const slugs = await getAllAlternativeSlugs();
  return slugs.map((slug) => ({ slug }));
}

export function generateStaticParams() {
  return prerenderedMarketingParams(allStaticParams);
}

export async function generateMetadata({
  params,
}: PageProps): Promise<Metadata> {
  const { locale, slug } = await params;
  const data = await getTranslatedAlternative(slug);

  if (!data) {
    return { title: "Alternative Not Found" };
  }

  return generateLocalizedPageMetadata({
    title: data.metaTitle,
    description: data.metaDescription,
    path: `/alternative-to/${slug}`,
    card: { title: `Looking past ${data.name}?`, pose: "door" },
    markdown: true,
    keywords: data.keywords,
    locale,
  });
}

function FitScorePip({ filled }: { readonly filled: boolean }) {
  return (
    <span
      className={`inline-block h-3 w-3 rounded-full ${filled ? "bg-success" : "bg-control"}`}
    />
  );
}

function FitScoreRow({ score }: { readonly score: number }) {
  return (
    <div className="flex items-center gap-1.5">
      {[0, 1, 2, 3, 4].map((i) => (
        <FitScorePip key={`pip-${i}`} filled={i < score} />
      ))}
      <span className="ml-1 text-sm text-ink-muted">{score}/5</span>
    </div>
  );
}

type Translator = Awaited<ReturnType<typeof getTranslations>>;

interface AlternativeArticleProps {
  readonly t: Translator;
  readonly data: NonNullable<
    Awaited<ReturnType<typeof getTranslatedAlternative>>
  >;
  readonly slug: string;
  readonly hasComparisonPage: boolean;
  readonly marketplacePath: string | null;
  readonly relatedAlternatives: Awaited<
    ReturnType<typeof getTranslatedAlternatives>
  >;
  readonly relatedComparisons: Awaited<
    ReturnType<typeof getTranslatedComparisons>
  >;
  readonly docsGuides: readonly DocsGuideLink[];
}

function AlternativeArticle({
  t,
  data,
  slug,
  hasComparisonPage,
  marketplacePath,
  relatedAlternatives,
  relatedComparisons,
  docsGuides,
}: AlternativeArticleProps) {
  return (
    <article className="mx-auto max-w-4xl px-6 pt-36 pb-24">
      <PageBreadcrumbs
        className="mb-8"
        items={[
          { label: t("common.home"), href: "/" },
          { label: t("alternatives.breadcrumb"), href: "/alternative-to" },
          { label: t("alternatives.best_alternative", { name: data.name }) },
        ]}
      />

      {/* Hero */}
      <header className="mb-16">
        <div className="mb-5">
          <VersusLogos name={data.name} slug={data.slug} loading="eager" />
        </div>
        <h1 className="title-page mb-4">
          {t("alternatives.best_alternative_year", { name: data.name })}
        </h1>
        <p className="text-xl leading-relaxed text-ink-muted">{data.tagline}</p>
      </header>

      {/* Why people look */}
      <section className="mb-16">
        <ProseParagraphs
          text={data.whyPeopleLook}
          className="text-lg leading-relaxed text-ink-body"
        />
        {data.sponsoredPlacement && (
          <div className="mt-8">
            <PickCard
              name={data.sponsoredPlacement.name}
              slug={data.sponsoredPlacement.slug}
              tagline={data.sponsoredPlacement.tagline}
              paragraphs={data.sponsoredPlacement.paragraphs}
              links={data.sponsoredPlacement.links.map((link) => ({
                ...link,
                sponsored: true,
              }))}
              sponsoredLabel={data.sponsoredPlacement.label}
              headingLevel="h2"
            />
          </div>
        )}
      </section>

      {/* Pain points */}
      <section className="mb-16">
        <h2 className="title-section mb-6">
          {t("alternatives.why_people_look", { name: data.name })}
        </h2>
        <ul className="space-y-4">
          {data.painPoints.map((point) => (
            <li
              key={point}
              className={surfaceVariants({
                className:
                  "rounded-[2rem] flex items-start gap-3 text-ink-body",
              })}
            >
              <span className="mt-0.5 text-danger shrink-0">&#x2212;</span>
              <span>{point}</span>
            </li>
          ))}
        </ul>
      </section>

      {/* GAIA fit score */}
      <section
        className={surfaceVariants({
          size: "lg",
          className: "rounded-[2rem] mb-16",
        })}
      >
        <h2 className="title-part mb-2">
          {t("alternatives.how_well_replace", { name: data.name })}
        </h2>
        <p className="mb-4 text-sm text-ink-faint">
          {t("alternatives.honest_fit_score")}
        </p>
        <FitScoreRow score={data.gaiaFitScore} />
      </section>

      {/* What GAIA replaces */}
      <section className="mb-16">
        <h2 className="title-section mb-6">
          {t("alternatives.what_gaia_replaces", { name: data.name })}
        </h2>
        <ul className="space-y-3">
          {data.gaiaReplaces.map((item) => (
            <li key={item} className="flex items-start gap-3 text-ink-body">
              <Tick02Icon
                width={18}
                height={18}
                className="mt-1 shrink-0 text-accent"
              />
              <span>{item}</span>
            </li>
          ))}
        </ul>
      </section>

      {/* Comparison table */}
      {data.comparisonRows && data.comparisonRows.length > 0 && (
        <section className="mb-16">
          <h2 className="title-section mb-6">
            {t("alternatives.feature_comparison", { name: data.name })}
          </h2>
          <GaiaVsTable
            competitor={{ name: data.name, slug: data.slug }}
            featureLabel={t("alternatives.feature_column")}
            gaiaLabel={t("alternatives.gaia_column")}
            rows={data.comparisonRows}
          />
        </section>
      )}

      {/* GAIA advantages */}
      <section className="mb-16">
        <h2 className="title-section mb-6">
          {t("alternatives.where_gaia_further")}
        </h2>
        <ul className="space-y-3">
          {data.gaiaAdvantages.map((advantage) => (
            <li
              key={advantage}
              className="flex items-start gap-3 text-ink-body"
            >
              <Tick02Icon
                width={18}
                height={18}
                className="mt-1 shrink-0 text-accent"
              />
              <span>{advantage}</span>
            </li>
          ))}
        </ul>
      </section>

      {/* Migration steps */}
      <section className="mb-16">
        <h2 className="title-section mb-6">
          {t("alternatives.how_to_migrate", { name: data.name })}
        </h2>
        <ol className="space-y-4">
          {data.migrationSteps.map((step, index) => (
            <li
              key={step}
              className={surfaceVariants({
                className: "rounded-[2rem] flex items-start gap-4",
              })}
            >
              <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-success-soft text-sm font-semibold text-success">
                {index + 1}
              </span>
              <span className="mt-1 text-ink-body">{step}</span>
            </li>
          ))}
        </ol>
      </section>

      {/* FAQ */}
      <section className="mb-16">
        <h2 className="title-section mb-6">{t("common.faq")}</h2>
        <FAQAccordion faqs={data.faqs} />
      </section>

      {/* Connect CTA: only rendered when the marketplace page exists */}
      {marketplacePath && (
        <section
          className={surfaceVariants({
            size: "lg",
            className: "rounded-[2rem] mb-16",
          })}
        >
          <h2 className="title-part mb-3 flex items-center gap-2.5">
            <BrandIcon name={data.name} slug={data.slug} size={22} decorative />
            <span>Connect {data.name} to GAIA</span>
          </h2>
          <p className="mb-6 leading-relaxed text-ink-muted">
            Use {data.name} with your AI assistant: connect it in under two
            minutes, then automate {data.name} workflows in plain English.
          </p>
          <SiteLink
            href={marketplacePath}
            className={buttonVariants({ variant: "primary" })}
          >
            Connect {data.name}
          </SiteLink>
        </section>
      )}

      <AlternativeRelatedLinks
        t={t}
        relatedAlternatives={relatedAlternatives}
        relatedComparisons={relatedComparisons}
      />

      <DocsGuidesSection
        heading={t("common.docs_guides")}
        guides={docsGuides}
      />

      {/* Cross-link to comparison page */}
      {hasComparisonPage && (
        <section className="mb-16 border-t border-line pt-8">
          <p className="text-sm text-ink-faint">
            {t("alternatives.want_comparison")}{" "}
            <SiteLink
              href={`/compare/${slug}`}
              className="text-ink-muted underline underline-offset-2 hover:text-ink"
            >
              {t("alternatives.see_comparison", { name: data.name })} &rarr;
            </SiteLink>
          </p>
        </section>
      )}

      {/* Explore more */}
      <section className="mb-16">
        <h2 className="title-section mb-6">{t("common.explore_more")}</h2>
        <div className="grid gap-4 sm:grid-cols-3">
          <LinkCard
            href="/alternative-to"
            title={t("alternatives.hub_title")}
            description={t("alternatives.hub_subtitle")}
            clamp
          />
          <LinkCard
            href="/compare"
            title={t("alternatives.gaia_vs_competitors")}
            description={t("alternatives.gaia_vs_competitors_desc")}
          />
          <LinkCard
            href="/for"
            title={t("alternatives.gaia_for_role")}
            description={t("alternatives.gaia_for_role_desc")}
          />
        </div>
      </section>
    </article>
  );
}

export default async function AlternativePage({ params }: PageProps) {
  const { locale, slug } = await params;
  setRequestLocale(locale);
  const [t, data, comparisonData, allComparisons, allAlternatives] =
    await Promise.all([
      getTranslations(),
      getTranslatedAlternative(slug),
      getTranslatedComparison(slug),
      getTranslatedComparisons(),
      getTranslatedAlternatives(),
    ]);

  if (!data) {
    notFound();
  }

  // "Connect {name}" CTA only where the marketplace slug verifiably exists.
  const marketplacePath = await getMarketplacePath(slug);

  const hasComparisonPage =
    comparisonData !== undefined && !isRedirectedPath(`/compare/${slug}`);

  const currentCategory = COMPARISON_CATEGORIES[slug] ?? "Other";
  const relatedComparisons = allComparisons
    .filter(
      (c) =>
        c.slug !== slug && COMPARISON_CATEGORIES[c.slug] === currentCategory,
    )
    .slice(0, 3);

  const relatedAlternatives = relatedInGroup(
    allAlternatives,
    slug,
    (alternative) => alternative.category,
  );

  const docsGuides = ALTERNATIVE_DOCS_LINKS[slug] ?? [];

  const webPageSchema = generateWebPageSchema(
    data.metaTitle,
    data.metaDescription,
    `${siteConfig.url}/alternative-to/${slug}`,
    [
      { name: "Home", url: siteConfig.url },
      { name: "Alternatives", url: `${siteConfig.url}/alternative-to` },
      {
        name: `Best ${data.name} Alternative`,
        url: `${siteConfig.url}/alternative-to/${slug}`,
      },
    ],
    data.updated ? { modified: data.updated } : undefined,
  );

  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    { name: "Alternatives", url: `${siteConfig.url}/alternative-to` },
    {
      name: `Best ${data.name} Alternative`,
      url: `${siteConfig.url}/alternative-to/${slug}`,
    },
  ]);

  const faqSchema = generateFAQSchema(data.faqs);

  const howToSchema = generateHowToSchema(
    `How to migrate from ${data.name} to GAIA`,
    `Step-by-step guide to switching from ${data.name} to GAIA.`,
    data.migrationSteps.map((step) => ({ name: step, text: step })),
  );

  return (
    <>
      <JsonLd
        data={[
          webPageSchema,
          breadcrumbSchema,
          faqSchema,
          howToSchema,
          generateProductSchema(),
        ]}
      />

      <AlternativeArticle
        t={t}
        data={data}
        slug={slug}
        hasComparisonPage={hasComparisonPage}
        marketplacePath={marketplacePath}
        relatedAlternatives={relatedAlternatives}
        relatedComparisons={relatedComparisons}
        docsGuides={docsGuides}
      />

      <FinalSection />
    </>
  );
}
