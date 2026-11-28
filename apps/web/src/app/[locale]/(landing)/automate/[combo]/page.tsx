import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import type { ReactNode } from "react";
import { EffectMarketingAutomateDetailBranch } from "@/components/effect/EffectMarketingBranch";
import { ComboAppIcon } from "@/components/seo/ComboAppIcons";
import DocsGuidesSection from "@/components/seo/DocsGuidesSection";
import FAQAccordion from "@/components/seo/FAQAccordion";
import JsonLd from "@/components/seo/JsonLd";
import { RelatedAutomationsGrid } from "@/components/seo/RelatedAutomationsGrid";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import { getAllAlternativeSlugs } from "@/features/alternatives/data/alternativesData";
import { getAllComparisonSlugs } from "@/features/comparisons/data/comparisonsData";
import { getAllComboSlugs } from "@/features/integrations/data/combosData";
import {
  getTranslatedCombo,
  getTranslatedCombos,
} from "@/features/integrations/data/getTranslatedCombo";
import {
  appPagePath,
  comboAppsOf,
} from "@/features/integrations/lib/comboApps";
import { relatedComboRows } from "@/features/integrations/lib/relatedCombos";
import { getMarketplacePath } from "@/features/integrations/lib/serverMarketplaceApi";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import { localizePath } from "@/i18n/config";
import { generateLocalizedPageMetadata } from "@/i18n/getAlternates";
import { isTranslatedPath } from "@/i18n/translatedRoutes";
import { getAutomateDocsLinks } from "@/lib/docs-links";
import { prerenderedMarketingParams } from "@/lib/selfhost";
import {
  generateBreadcrumbSchema,
  generateFAQSchema,
  generateHowToSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";
import { ComboIntro, ComboUseCases } from "./ComboContent";
import { ComboHowItWorks } from "./ComboHowItWorks";
import { ComboCompareLinks, ComboIntegrationLinks } from "./ComboLinkSections";
import { ComboMoreLink } from "./ComboRelatedLinks";
import { ComboBreadcrumb, ComboHero } from "./ComboSections";

interface PageProps {
  readonly params: Promise<{
    readonly locale: string;
    readonly combo: string;
  }>;
  readonly searchParams: Promise<{ effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

/** The href `SiteLink`/`PageBreadcrumbs` would render for this locale. */
const localize = (href: string, locale: string) =>
  isTranslatedPath(href) ? localizePath(href, locale) : href;

/**
 * Split `more_automations_with` around the `<app>` element, so the Effect page
 * can put the app's logo where React's `t.rich` callback does. The marker is a
 * NUL byte, which no translated message contains.
 */
function splitAppHeading(node: ReactNode): { before: string; after: string } {
  const text = Array.isArray(node) ? node.join("") : String(node);
  const segments = text.split("\u0000");
  return { before: segments[0] ?? "", after: segments[2] ?? "" };
}

async function allStaticParams() {
  const slugs = await getAllComboSlugs();
  return slugs.map((slug) => ({ combo: slug }));
}

export function generateStaticParams() {
  return prerenderedMarketingParams(allStaticParams);
}

export const dynamicParams = false;

export async function generateMetadata({
  params,
}: PageProps): Promise<Metadata> {
  const { locale, combo } = await params;
  const data = await getTranslatedCombo(combo);

  if (!data) {
    return { title: "Integration Not Found" };
  }

  return generateLocalizedPageMetadata({
    title: data.metaTitle,
    description: data.metaDescription,
    path: `/automate/${combo}`,
    keywords: data.keywords,
    locale,
  });
}

export default async function AutomateComboPage({
  params,
  searchParams,
}: PageProps) {
  const { locale, combo } = await params;
  setRequestLocale(locale);
  const [t, data, allCombos, comparisonSlugs, alternativeSlugs] =
    await Promise.all([
      getTranslations(),
      getTranslatedCombo(combo),
      getTranslatedCombos(),
      getAllComparisonSlugs(),
      getAllAlternativeSlugs(),
    ]);

  if (!data) {
    notFound();
  }
  // getTranslatedCombos is _slugs-driven (victims excluded), so every entry
  // here links a live page.
  const relatedRows = relatedComboRows(data, allCombos);

  const docsGuides = getAutomateDocsLinks(data.toolASlug, data.toolBSlug);

  const pageUrl = `${siteConfig.url}/automate/${combo}`;

  const breadcrumbItems = [
    { name: "Home", url: siteConfig.url },
    { name: "Automate", url: `${siteConfig.url}/automate` },
    {
      name: `${data.toolA} + ${data.toolB}`,
      url: pageUrl,
    },
  ];

  const breadcrumbSchema = generateBreadcrumbSchema(breadcrumbItems);

  const webPageSchema = generateWebPageSchema(
    data.metaTitle,
    data.metaDescription,
    pageUrl,
    breadcrumbItems,
  );

  const howToSchema = generateHowToSchema(
    `How to automate ${data.toolA} + ${data.toolB} with GAIA`,
    `Set up automated workflows between ${data.toolA} and ${data.toolB} using GAIA in three steps.`,
    data.howItWorks.map((h) => ({ name: h.step, text: h.description })),
  );

  const faqSchema = generateFAQSchema(data.faqs);

  // Direct detail links where the marketplace slug verifiably exists;
  // otherwise the search page stays the fallback (never link a 404).
  const [toolAPath, toolBPath] = await Promise.all([
    getMarketplacePath(data.toolASlug),
    getMarketplacePath(data.toolBSlug),
  ]);
  // URLSearchParams spells a space "+", the form the marketplace URL settles on, so the link never hops.
  const marketplaceSearch = (tool: string) =>
    `/marketplace?${new URLSearchParams({ search: tool })}`;
  const toolAHref = toolAPath ?? marketplaceSearch(data.toolA);
  const toolBHref = toolBPath ?? marketplaceSearch(data.toolB);

  // Head-to-head and alternative guides keyed by the same tool slugs the
  // combo datasets use; only link pages that verifiably exist (never a 404).
  const compareHrefFor = (toolSlug: string): string | null => {
    if (comparisonSlugs.includes(toolSlug)) return `/compare/${toolSlug}`;
    if (alternativeSlugs.includes(toolSlug)) {
      return `/alternative-to/${toolSlug}`;
    }
    return null;
  };
  const toolACompareHref = compareHrefFor(data.toolASlug);
  const toolBCompareHref = compareHrefFor(data.toolBSlug);

  const { effect } = await searchParams;

  if (effect === "1" && EFFECT_UI_ENABLED) {
    const compareCards = [
      toolACompareHref === null
        ? null
        : {
            href: localize(toolACompareHref, locale),
            title: `GAIA vs ${data.toolA}: full comparison`,
            description: `See how GAIA compares to ${data.toolA} head-to-head.`,
          },
      toolBCompareHref === null
        ? null
        : {
            href: localize(toolBCompareHref, locale),
            title: `GAIA vs ${data.toolB}: full comparison`,
            description: `See how GAIA compares to ${data.toolB} head-to-head.`,
          },
    ].filter((card) => card !== null);

    return (
      <>
        <JsonLd
          data={[webPageSchema, breadcrumbSchema, howToSchema, faqSchema]}
        />
        <EffectMarketingAutomateDetailBranch
          apiBaseUrl={API_BASE_URL}
          content={{
            breadcrumbs: [
              { label: t("common.home"), href: localize("/", locale) },
              {
                label: t("automate.breadcrumb"),
                href: localize("/automate", locale),
              },
              { label: `${data.toolA} + ${data.toolB}`, href: null },
            ],
            badges: {
              integration: t("common.integration"),
              poweredBy: t("common.powered_by_gaia"),
            },
            heading: t("automate.automate_with_gaia", {
              toolA: data.toolA,
              toolB: data.toolB,
            }),
            tagline: data.tagline,
            intro: data.intro,
            useCases: {
              heading: `${data.useCases.length} ${t("automate.things_you_can_automate")}`,
              subtitle: t("automate.everything_gaia_can_do", {
                toolA: data.toolA,
                toolB: data.toolB,
              }),
              items: data.useCases,
            },
            howItWorks: {
              heading: t("automate.how_to_set_it_up"),
              subtitle: t("automate.connect_in_steps", {
                toolA: data.toolA,
                toolB: data.toolB,
              }),
              steps: data.howItWorks.map((step) => ({
                title: step.step,
                description: step.description,
              })),
            },
            faq: { heading: t("common.faq"), items: data.faqs },
            integrations: {
              heading: t("automate.explore_integrations"),
              items: [
                {
                  href: localize(toolAHref, locale),
                  title: t("automate.tool_integration", { tool: data.toolA }),
                  description: t("automate.see_everything_gaia", {
                    tool: data.toolA,
                  }),
                },
                {
                  href: localize(toolBHref, locale),
                  title: t("automate.tool_integration", { tool: data.toolB }),
                  description: t("automate.discover_automations", {
                    tool: data.toolB,
                  }),
                },
              ],
            },
            comparisons:
              compareCards.length === 0
                ? null
                : { heading: "Compare the tools", items: compareCards },
            relatedRows: relatedRows.map((row) => ({
              ...splitAppHeading(
                t.rich("automate.more_automations_with", {
                  name: row.app.name,
                  app: (chunks) => `\u0000${chunks}\u0000`,
                }),
              ),
              app: row.app,
              combos: row.combos.map((related) => ({
                slug: related.slug,
                title: `${related.toolA} + ${related.toolB}`,
                tagline: related.tagline,
                apps: comboAppsOf(related),
              })),
              allLink: {
                href: localize(appPagePath(row.app.slug), locale),
                label: t("automate.all_app_automations", {
                  count: row.total,
                  app: row.app.name,
                }),
              },
            })),
            docs: { heading: t("common.docs_guides"), guides: docsGuides },
            more: {
              heading: t("automate.explore_more_combos"),
              description: t("automate.gaia_supports_combos"),
              label: t("common.browse_marketplace"),
              href: "/marketplace",
            },
            hrefPrefix: localizePath("", locale).replace(/\/$/, ""),
          }}
        />
      </>
    );
  }

  return (
    <>
      <JsonLd
        data={[webPageSchema, breadcrumbSchema, howToSchema, faqSchema]}
      />

      <article className="mx-auto max-w-4xl px-6 pt-36 pb-24">
        <ComboBreadcrumb data={data} t={t} />
        <ComboHero data={data} t={t} />
        <ComboIntro data={data} />
        <ComboUseCases data={data} t={t} />
        <ComboHowItWorks data={data} t={t} />
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-white">
            {t("common.faq")}
          </h2>
          <FAQAccordion faqs={data.faqs} />
        </section>
        <ComboIntegrationLinks
          data={data}
          toolAHref={toolAHref}
          toolBHref={toolBHref}
          t={t}
        />
        <ComboCompareLinks
          data={data}
          toolACompareHref={toolACompareHref}
          toolBCompareHref={toolBCompareHref}
        />
        {relatedRows.map((row) => (
          <RelatedAutomationsGrid
            key={row.app.slug}
            heading={t.rich("automate.more_automations_with", {
              name: row.app.name,
              app: (chunks) => (
                <span className="inline-flex items-center gap-2 align-middle">
                  <ComboAppIcon app={row.app} />
                  {chunks}
                </span>
              ),
            })}
            combos={row.combos}
            headingClassName="text-2xl font-semibold text-white"
            allLink={{
              href: appPagePath(row.app.slug),
              label: t("automate.all_app_automations", {
                count: row.total,
                app: row.app.name,
              }),
            }}
          />
        ))}
        <DocsGuidesSection
          heading={t("common.docs_guides")}
          guides={docsGuides}
          headingClassName="mb-6 text-2xl font-semibold text-white"
        />
        <ComboMoreLink t={t} />
      </article>

      <FinalSection />
    </>
  );
}
