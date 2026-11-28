import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { EffectMarketingCompareDetailBranch } from "@/components/effect/EffectMarketingBranch";
import ComparisonTable from "@/components/seo/ComparisonTable";
import DocsGuidesSection from "@/components/seo/DocsGuidesSection";
import FAQAccordion from "@/components/seo/FAQAccordion";
import JsonLd from "@/components/seo/JsonLd";
import { PageBreadcrumbs } from "@/components/seo/PageBreadcrumbs";
import { ProseParagraphs } from "@/components/seo/ProseParagraphs";
import { SiteLink } from "@/components/seo/SiteLink";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import { getTranslatedAlternative } from "@/features/alternatives/data/getTranslatedAlternative";
import { comparisonCategoryOf } from "@/features/comparisons/data/comparisonCategories";
import {
  type ComparisonData,
  getAllComparisonSlugs,
} from "@/features/comparisons/data/comparisonsData";
import {
  getTranslatedComparison,
  getTranslatedComparisons,
} from "@/features/comparisons/data/getTranslatedComparison";
import { getMarketplacePath } from "@/features/integrations/lib/serverMarketplaceApi";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import { getTranslatedPersona } from "@/features/personas/data/getTranslatedPersona";
import type { PersonaData } from "@/features/personas/data/personasData";
import { localizePath } from "@/i18n/config";
import { generateLocalizedPageMetadata } from "@/i18n/getAlternates";
import { isTranslatedPath } from "@/i18n/translatedRoutes";
import { isRedirectedPath } from "@/lib/canonicalLinks";
import { COMPARE_DOCS_LINKS, type DocsGuideLink } from "@/lib/docs-links";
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
  readonly searchParams: Promise<{ effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

type Translator = Awaited<ReturnType<typeof getTranslations>>;

/** The href `SiteLink`/`PageBreadcrumbs` would render for this locale. */
const localize = (href: string, locale: string) =>
  isTranslatedPath(href) ? localizePath(href, locale) : href;

/** The marketplace CTA's copy, as the JSX below writes it. */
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
 * The same snapshot the React branch renders, resolved into the props the
 * Effect UI detail page takes: translated strings, related links with their
 * localized hrefs, and `NullOr` for every section React renders conditionally.
 */
function compareDetailContent(args: {
  readonly locale: string;
  readonly t: Translator;
  readonly data: ComparisonData;
  readonly hasAlternativePage: boolean;
  readonly currentCategory: string;
  readonly relatedComparisons: readonly ComparisonData[];
  readonly relatedPersonas: readonly PersonaData[];
  readonly marketplacePath: string | null;
  readonly docsGuides: readonly DocsGuideLink[];
}) {
  const {
    locale,
    t,
    data,
    hasAlternativePage,
    currentCategory,
    relatedComparisons,
    relatedPersonas,
    marketplacePath,
    docsGuides,
  } = args;
  const title = t("comparisons.gaia_vs", { name: data.name });

  return {
    breadcrumbs: [
      { label: t("common.home"), href: localize("/", locale) },
      {
        label: t("comparisons.breadcrumb"),
        href: localize("/compare", locale),
      },
      { label: title, href: null },
    ],
    heading: title,
    description: data.description,
    intro: data.intro,
    comparison: {
      heading: t("comparisons.feature_comparison"),
      ariaLabel: `GAIA vs ${data.name} feature comparison`,
      columns: {
        feature: t("comparisons.feature_column"),
        gaia: t("comparisons.gaia_column"),
        competitor: data.name,
      },
      rows: data.rows,
    },
    advantages: {
      gaiaHeading: t("comparisons.why_choose_gaia"),
      competitorHeading: t("comparisons.where_excels", { name: data.name }),
      gaia: data.gaiaAdvantages,
      competitor: data.competitorAdvantages,
    },
    verdict: { heading: t("comparisons.the_verdict"), text: data.verdict },
    connect: connectContent(data.name, marketplacePath),
    faq: { heading: t("common.faq"), faqs: data.faqs },
    alternativeLink: hasAlternativePage
      ? {
          prefix: t("comparisons.looking_for_alternative", {
            name: data.name,
          }),
          label: `${t("comparisons.see_complete_guide")} \u2192 ${t(
            "comparisons.best_alternative_year",
            { name: data.name },
          )}`,
          href: localize(`/alternative-to/${data.slug}`, locale),
        }
      : null,
    relatedComparisons:
      relatedComparisons.length === 0
        ? null
        : {
            heading: t("comparisons.compare_more_tools", {
              category: currentCategory,
            }),
            items: relatedComparisons.map((comparison) => ({
              href: localize(`/compare/${comparison.slug}`, locale),
              title: t("comparisons.gaia_vs", { name: comparison.name }),
              description: comparison.tagline,
            })),
          },
    relatedPersonas:
      relatedPersonas.length === 0
        ? null
        : {
            heading: t("comparisons.gaia_for_role"),
            items: relatedPersonas.map((persona) => ({
              href: localize(`/for/${persona.slug}`, locale),
              title: t("comparisons.gaia_for_persona", { role: persona.role }),
              description: persona.metaDescription,
            })),
          },
    docs: { heading: t("common.docs_guides"), guides: docsGuides },
    explore: {
      heading: t("common.explore_more"),
      items: [
        {
          href: localize("/learn", locale),
          title: t("comparisons.ai_glossary"),
          description: t("comparisons.ai_glossary_desc", { name: data.name }),
        },
        {
          href: localize("/for", locale),
          title: t("comparisons.gaia_for_role"),
          description: t("comparisons.gaia_for_role_desc"),
        },
      ],
    },
  };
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
    keywords: data.keywords,
    locale,
  });
}

export default async function ComparisonPage({
  params,
  searchParams,
}: PageProps) {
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

  const currentCategory = comparisonCategoryOf({ slug });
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

  // The `?effect=1` preview is read last: a missing slug has already called
  // `notFound()`, and the flag is a build-time constant, so a production build
  // never touches `searchParams` here and the route keeps its static prerender.
  let effectPreview = false;
  if (EFFECT_UI_ENABLED) {
    const { effect } = await searchParams;
    effectPreview = effect === "1";
  }

  if (effectPreview) {
    return (
      <>
        <JsonLd
          data={[webPageSchema, breadcrumbSchema, faqSchema, productSchema]}
        />
        <EffectMarketingCompareDetailBranch
          apiBaseUrl={API_BASE_URL}
          content={compareDetailContent({
            locale,
            t,
            data,
            hasAlternativePage,
            currentCategory,
            relatedComparisons,
            relatedPersonas: relatedPersonaData,
            marketplacePath:
              marketplacePath === null
                ? null
                : localize(marketplacePath, locale),
            docsGuides,
          })}
        />
      </>
    );
  }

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
          <h1 className="mb-4 font-serif text-5xl font-normal text-white md:text-6xl">
            {t("comparisons.gaia_vs", { name: data.name })}
          </h1>
          <p className="text-xl leading-relaxed text-zinc-400">
            {data.description}
          </p>
        </header>

        {/* Introduction */}
        <section className="mb-16">
          <ProseParagraphs
            text={data.intro}
            className="text-lg leading-relaxed text-zinc-300"
          />
        </section>

        {/* Comparison Table */}
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-white">
            {t("comparisons.feature_comparison")}
          </h2>
          <ComparisonTable
            ariaLabel={`GAIA vs ${data.name} feature comparison`}
            columns={[
              {
                key: "feature",
                label: t("comparisons.feature_column"),
                headerClassName: "text-zinc-500",
                cellClassName: "font-medium text-zinc-300",
              },
              {
                key: "gaia",
                label: t("comparisons.gaia_column"),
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
            rows={data.rows}
          />
        </section>

        {/* Advantages */}
        <div className="mb-16 grid gap-8 md:grid-cols-2">
          <section>
            <h2 className="mb-4 text-2xl font-semibold text-emerald-400">
              {t("comparisons.why_choose_gaia")}
            </h2>
            <ul className="space-y-3">
              {data.gaiaAdvantages.map((advantage) => (
                <li
                  key={advantage}
                  className="flex items-start gap-3 text-zinc-300"
                >
                  <span className="mt-1 text-emerald-400">+</span>
                  <span>{advantage}</span>
                </li>
              ))}
            </ul>
          </section>
          <section>
            <h2 className="mb-4 text-2xl font-semibold text-zinc-400">
              {t("comparisons.where_excels", { name: data.name })}
            </h2>
            <ul className="space-y-3">
              {data.competitorAdvantages.map((advantage) => (
                <li
                  key={advantage}
                  className="flex items-start gap-3 text-zinc-400"
                >
                  <span className="mt-1">+</span>
                  <span>{advantage}</span>
                </li>
              ))}
            </ul>
          </section>
        </div>

        {/* Verdict */}
        <section className="mb-16 rounded-3xl bg-zinc-800 p-8">
          <h2 className="mb-4 text-2xl font-semibold text-white">
            {t("comparisons.the_verdict")}
          </h2>
          <ProseParagraphs
            text={data.verdict}
            className="text-lg leading-relaxed text-zinc-300"
          />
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

        {/* FAQ */}
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-white">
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
          relatedComparisons={relatedComparisons}
          relatedPersonas={relatedPersonaData}
          t={t}
        />

        <DocsGuidesSection
          heading={t("common.docs_guides")}
          guides={docsGuides}
        />

        <CompareExploreMore name={data.name} t={t} />
      </article>
      <FinalSection />
    </>
  );
}
