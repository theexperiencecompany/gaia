import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { EffectMarketingAlternativeDetailBranch } from "@/components/effect/EffectMarketingBranch";
import ComparisonTable from "@/components/seo/ComparisonTable";
import DocsGuidesSection from "@/components/seo/DocsGuidesSection";
import FAQAccordion from "@/components/seo/FAQAccordion";
import JsonLd from "@/components/seo/JsonLd";
import { PageBreadcrumbs } from "@/components/seo/PageBreadcrumbs";
import { ProseParagraphs } from "@/components/seo/ProseParagraphs";
import { SiteLink } from "@/components/seo/SiteLink";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import {
  type AlternativeData,
  getAllAlternativeSlugs,
} from "@/features/alternatives/data/alternativesData";
import {
  getTranslatedAlternative,
  getTranslatedAlternatives,
} from "@/features/alternatives/data/getTranslatedAlternative";
import { COMPARISON_CATEGORIES } from "@/features/comparisons/data/categories";
import type { ComparisonData } from "@/features/comparisons/data/comparisonsData";
import {
  getTranslatedComparison,
  getTranslatedComparisons,
} from "@/features/comparisons/data/getTranslatedComparison";
import { getMarketplacePath } from "@/features/integrations/lib/serverMarketplaceApi";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import { localizePath } from "@/i18n/config";
import { generateLocalizedPageMetadata } from "@/i18n/getAlternates";
import { isTranslatedPath } from "@/i18n/translatedRoutes";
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

interface PageProps {
  readonly params: Promise<{
    readonly locale: string;
    readonly slug: string;
  }>;
  readonly searchParams: Promise<{ effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

/** The href `SiteLink`/`PageBreadcrumbs` would render for this locale. */
const localize = (href: string, locale: string) =>
  isTranslatedPath(href) ? localizePath(href, locale) : href;

/** The marketplace CTA's copy, as `AlternativeArticle` writes it. */
function connectContent(name: string, marketplacePath: string | null) {
  if (!marketplacePath) return null;
  return {
    heading: `Connect ${name} to GAIA`,
    description: `Use ${name} with your AI assistant: connect it in under two minutes, then automate ${name} workflows in plain English.`,
    href: marketplacePath,
    label: `Connect ${name}`,
  };
}

/**
 * The same snapshot `AlternativeArticle` renders, resolved into the props the
 * Effect UI detail page takes: translated strings, related links with their
 * localized hrefs, and `NullOr` for every section React renders conditionally.
 */
function alternativeDetailContent(args: {
  readonly locale: string;
  readonly slug: string;
  readonly t: Translator;
  readonly data: AlternativeData;
  readonly hasComparisonPage: boolean;
  readonly marketplacePath: string | null;
  readonly relatedAlternatives: readonly AlternativeData[];
  readonly relatedComparisons: readonly ComparisonData[];
  readonly docsGuides: readonly DocsGuideLink[];
}) {
  const {
    locale,
    slug,
    t,
    data,
    hasComparisonPage,
    marketplacePath,
    relatedAlternatives,
    relatedComparisons,
    docsGuides,
  } = args;

  return {
    breadcrumbs: [
      { label: t("common.home"), href: localize("/", locale) },
      {
        label: t("alternatives.breadcrumb"),
        href: localize("/alternative-to", locale),
      },
      {
        label: t("alternatives.best_alternative", { name: data.name }),
        href: null,
      },
    ],
    heading: t("alternatives.best_alternative_year", { name: data.name }),
    tagline: data.tagline,
    whyPeopleLook: data.whyPeopleLook,
    painPoints: {
      heading: t("alternatives.why_people_look", { name: data.name }),
      items: data.painPoints,
    },
    fit: {
      heading: t("alternatives.how_well_replace", { name: data.name }),
      subtitle: t("alternatives.honest_fit_score"),
      score: data.gaiaFitScore,
    },
    replaces: {
      heading: t("alternatives.what_gaia_replaces", { name: data.name }),
      items: data.gaiaReplaces,
    },
    comparison:
      data.comparisonRows && data.comparisonRows.length > 0
        ? {
            heading: t("alternatives.feature_comparison", {
              name: data.name,
            }),
            ariaLabel: `GAIA vs ${data.name} feature comparison`,
            columns: {
              feature: t("alternatives.feature_column"),
              gaia: t("alternatives.gaia_column"),
              competitor: data.name,
            },
            rows: data.comparisonRows,
          }
        : null,
    gaiaAdvantages: {
      heading: t("alternatives.where_gaia_further"),
      items: data.gaiaAdvantages,
    },
    migration: {
      heading: t("alternatives.how_to_migrate", { name: data.name }),
      steps: data.migrationSteps,
    },
    faq: { heading: t("common.faq"), faqs: data.faqs },
    connect: connectContent(data.name, marketplacePath),
    relatedAlternatives:
      relatedAlternatives.length === 0
        ? null
        : {
            heading: t("alternatives.more_alternatives"),
            items: relatedAlternatives.map((alt) => ({
              href: localize(`/alternative-to/${alt.slug}`, locale),
              title: t("alternatives.best_alternative", { name: alt.name }),
              description: alt.tagline,
            })),
          },
    relatedComparisons:
      relatedComparisons.length === 0
        ? null
        : {
            heading: t("alternatives.people_also_consider"),
            items: relatedComparisons.map((comparison) => ({
              href: localize(`/compare/${comparison.slug}`, locale),
              title: t("alternatives.gaia_vs_name", {
                name: comparison.name,
              }),
              description: comparison.tagline,
            })),
          },
    docs: { heading: t("common.docs_guides"), guides: docsGuides },
    comparisonLink: hasComparisonPage
      ? {
          prefix: t("alternatives.want_comparison"),
          label: `${t("alternatives.see_comparison", { name: data.name })} \u2192`,
          href: localize(`/compare/${slug}`, locale),
        }
      : null,
    explore: {
      heading: t("common.explore_more"),
      items: [
        {
          href: localize("/compare", locale),
          title: t("alternatives.gaia_vs_competitors"),
          description: t("alternatives.gaia_vs_competitors_desc"),
        },
        {
          href: localize("/for", locale),
          title: t("alternatives.gaia_for_role"),
          description: t("alternatives.gaia_for_role_desc"),
        },
      ],
    },
  };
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
    keywords: data.keywords,
    locale,
  });
}

function FitScorePip({ filled }: { readonly filled: boolean }) {
  return (
    <span
      className={`inline-block h-3 w-3 rounded-full ${filled ? "bg-emerald-400" : "bg-zinc-700"}`}
    />
  );
}

function FitScoreRow({ score }: { readonly score: number }) {
  return (
    <div className="flex items-center gap-1.5">
      {[0, 1, 2, 3, 4].map((i) => (
        <FitScorePip key={`pip-${i}`} filled={i < score} />
      ))}
      <span className="ml-1 text-sm text-zinc-400">{score}/5</span>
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
        <h1 className="mb-4 font-serif text-5xl font-normal text-white md:text-6xl">
          {t("alternatives.best_alternative_year", { name: data.name })}
        </h1>
        <p className="text-xl leading-relaxed text-zinc-400">{data.tagline}</p>
      </header>

      {/* Why people look */}
      <section className="mb-16">
        <ProseParagraphs
          text={data.whyPeopleLook}
          className="text-lg leading-relaxed text-zinc-300"
        />
      </section>

      {/* Pain points */}
      <section className="mb-16">
        <h2 className="mb-6 text-3xl font-semibold text-white">
          {t("alternatives.why_people_look", { name: data.name })}
        </h2>
        <ul className="space-y-4">
          {data.painPoints.map((point) => (
            <li
              key={point}
              className="flex items-start gap-3 rounded-2xl bg-zinc-800 p-4 text-zinc-300"
            >
              <span className="mt-0.5 text-red-400 shrink-0">&#x2212;</span>
              <span>{point}</span>
            </li>
          ))}
        </ul>
      </section>

      {/* GAIA fit score */}
      <section className="mb-16 rounded-3xl bg-zinc-800 p-8">
        <h2 className="mb-2 text-2xl font-semibold text-white">
          {t("alternatives.how_well_replace", { name: data.name })}
        </h2>
        <p className="mb-4 text-sm text-zinc-500">
          {t("alternatives.honest_fit_score")}
        </p>
        <FitScoreRow score={data.gaiaFitScore} />
      </section>

      {/* What GAIA replaces */}
      <section className="mb-16">
        <h2 className="mb-6 text-3xl font-semibold text-white">
          {t("alternatives.what_gaia_replaces", { name: data.name })}
        </h2>
        <ul className="space-y-3">
          {data.gaiaReplaces.map((item) => (
            <li key={item} className="flex items-start gap-3 text-zinc-300">
              <span className="mt-1 text-emerald-400 shrink-0">&#x2714;</span>
              <span>{item}</span>
            </li>
          ))}
        </ul>
      </section>

      {/* Comparison table */}
      {data.comparisonRows && data.comparisonRows.length > 0 && (
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-white">
            {t("alternatives.feature_comparison", { name: data.name })}
          </h2>
          <ComparisonTable
            ariaLabel={`GAIA vs ${data.name} feature comparison`}
            columns={[
              {
                key: "feature",
                label: t("alternatives.feature_column"),
                headerClassName: "text-zinc-500",
                cellClassName: "font-medium text-zinc-300",
              },
              {
                key: "gaia",
                label: t("alternatives.gaia_column"),
                headerClassName: "text-primary",
                cellClassName: "text-emerald-400",
              },
              {
                key: "competitor",
                label: data.name,
                headerClassName: "text-zinc-400",
                cellClassName: "text-zinc-400",
              },
            ]}
            rows={data.comparisonRows}
          />
        </section>
      )}

      {/* GAIA advantages */}
      <section className="mb-16">
        <h2 className="mb-6 text-3xl font-semibold text-white">
          {t("alternatives.where_gaia_further")}
        </h2>
        <ul className="space-y-3">
          {data.gaiaAdvantages.map((advantage) => (
            <li
              key={advantage}
              className="flex items-start gap-3 text-zinc-300"
            >
              <span className="mt-1 text-emerald-400 shrink-0">+</span>
              <span>{advantage}</span>
            </li>
          ))}
        </ul>
      </section>

      {/* Migration steps */}
      <section className="mb-16">
        <h2 className="mb-6 text-3xl font-semibold text-white">
          {t("alternatives.how_to_migrate", { name: data.name })}
        </h2>
        <ol className="space-y-4">
          {data.migrationSteps.map((step, index) => (
            <li
              key={step}
              className="flex items-start gap-4 rounded-2xl bg-zinc-800 p-5"
            >
              <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-emerald-400/10 text-sm font-semibold text-emerald-400">
                {index + 1}
              </span>
              <span className="mt-1 text-zinc-300">{step}</span>
            </li>
          ))}
        </ol>
      </section>

      {/* FAQ */}
      <section className="mb-16">
        <h2 className="mb-6 text-3xl font-semibold text-white">
          {t("common.faq")}
        </h2>
        <FAQAccordion faqs={data.faqs} />
      </section>

      {/* Connect CTA: only rendered when the marketplace page exists */}
      {marketplacePath && (
        <section className="mb-16 rounded-3xl bg-zinc-800 p-8">
          <h2 className="mb-3 text-2xl font-semibold text-white">
            Connect {data.name} to GAIA
          </h2>
          <p className="mb-6 leading-relaxed text-zinc-400">
            Use {data.name} with your AI assistant: connect it in under two
            minutes, then automate {data.name} workflows in plain English.
          </p>
          <SiteLink
            href={marketplacePath}
            className="inline-flex items-center rounded-full bg-primary px-6 py-3 text-sm font-medium text-black transition-opacity hover:opacity-90"
          >
            Connect {data.name}
          </SiteLink>
        </section>
      )}

      {/* More Alternatives to Consider */}
      {relatedAlternatives.length > 0 && (
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-white">
            {t("alternatives.more_alternatives")}
          </h2>
          <div className="grid gap-4 sm:grid-cols-3">
            {relatedAlternatives.map((alt) => (
              <SiteLink
                key={alt.slug}
                href={`/alternative-to/${alt.slug}`}
                className="group rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50"
              >
                <h3 className="mb-1 text-base font-medium text-white group-hover:text-primary">
                  {t("alternatives.best_alternative", { name: alt.name })}
                </h3>
                <p className="text-xs text-zinc-400">{alt.tagline}</p>
              </SiteLink>
            ))}
          </div>
        </section>
      )}

      {/* People Also Consider */}
      {relatedComparisons.length >= 1 && (
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-white">
            {t("alternatives.people_also_consider")}
          </h2>
          <div className="grid gap-4 sm:grid-cols-3">
            {relatedComparisons.map((comp) => (
              <SiteLink
                key={comp.slug}
                href={`/compare/${comp.slug}`}
                className="group rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50"
              >
                <h3 className="mb-1 text-base font-medium text-white group-hover:text-primary">
                  {t("alternatives.gaia_vs_name", { name: comp.name })}
                </h3>
                <p className="text-xs text-zinc-400">{comp.tagline}</p>
              </SiteLink>
            ))}
          </div>
        </section>
      )}

      <DocsGuidesSection
        heading={t("common.docs_guides")}
        guides={docsGuides}
      />

      {/* Cross-link to comparison page */}
      {hasComparisonPage && (
        <section className="mb-16 border-t border-zinc-800 pt-8">
          <p className="text-sm text-zinc-500">
            {t("alternatives.want_comparison")}{" "}
            <SiteLink
              href={`/compare/${slug}`}
              className="text-zinc-400 underline underline-offset-2 hover:text-zinc-200"
            >
              {t("alternatives.see_comparison", { name: data.name })} &rarr;
            </SiteLink>
          </p>
        </section>
      )}

      {/* Explore more */}
      <section className="mb-16">
        <h2 className="mb-6 text-3xl font-semibold text-white">
          {t("common.explore_more")}
        </h2>
        <div className="grid gap-4 sm:grid-cols-2">
          <SiteLink
            href="/compare"
            className="group rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50"
          >
            <h3 className="mb-2 text-lg font-medium text-white transition-colors group-hover:text-primary">
              {t("alternatives.gaia_vs_competitors")}
            </h3>
            <p className="text-sm leading-relaxed text-zinc-400">
              {t("alternatives.gaia_vs_competitors_desc")}
            </p>
          </SiteLink>
          <SiteLink
            href="/for"
            className="group rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50"
          >
            <h3 className="mb-2 text-lg font-medium text-white transition-colors group-hover:text-primary">
              {t("alternatives.gaia_for_role")}
            </h3>
            <p className="text-sm leading-relaxed text-zinc-400">
              {t("alternatives.gaia_for_role_desc")}
            </p>
          </SiteLink>
        </div>
      </section>
    </article>
  );
}

export default async function AlternativePage({
  params,
  searchParams,
}: PageProps) {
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

  // The `?effect=1` preview is read last: a missing slug has already called
  // `notFound()`, and the flag is a build-time constant, so a production build
  // never touches `searchParams` here.
  let effectPreview = false;
  if (EFFECT_UI_ENABLED) {
    const { effect } = await searchParams;
    effectPreview = effect === "1";
  }

  if (effectPreview) {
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
        <EffectMarketingAlternativeDetailBranch
          apiBaseUrl={API_BASE_URL}
          content={alternativeDetailContent({
            locale,
            slug,
            t,
            data,
            hasComparisonPage,
            marketplacePath:
              marketplacePath === null
                ? null
                : localize(marketplacePath, locale),
            relatedAlternatives,
            relatedComparisons,
            docsGuides,
          })}
        />
      </>
    );
  }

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
