import type { MarketplaceDetailProps } from "@heygaia/effect-ui/pages/marketing/MarketplaceDetailPage";
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { EffectMarketingMarketplaceDetailBranch } from "@/components/effect/EffectMarketingBranch";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import { getTranslatedAlternative } from "@/features/alternatives/data/getTranslatedAlternative";
import { getComparison } from "@/features/comparisons/data/comparisonsData";
import { getAllCombos } from "@/features/integrations/data/combosData";
import {
  getAllCommunityIntegrations,
  getCommunityIntegrations,
  getIntegrationWorkflows,
  getNativeIntegrations,
  getPublicIntegration,
} from "@/features/integrations/lib/serverMarketplaceApi";
import type { CommunityIntegration } from "@/features/integrations/types";
import { isRedirectedPath } from "@/lib/canonicalLinks";
import {
  getMarketplaceFallbackGuides,
  MARKETPLACE_DOCS_LINKS,
} from "@/lib/docs-links";
import { prerenderedMarketingParams } from "@/lib/selfhost";
import {
  generateBreadcrumbSchema,
  generateFAQSchema,
  generateHowToSchema,
  generatePageMetadata,
  generatePersonSchema,
  generateProOffer,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";
import { IntegrationDetailClient } from "./client";
import {
  generateIntegrationDescription,
  generateIntegrationTitle,
} from "./integrationMeta";

export const revalidate = 60;

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

/**
 * Generate static params for all public integrations (community + native).
 * This enables search engines to crawl and index all integration pages.
 * Uses slug for SEO-friendly URLs.
 */
async function allStaticParams() {
  const [native, community] = await Promise.all([
    getNativeIntegrations(),
    getAllCommunityIntegrations(),
  ]);
  const slugs = new Set([...native, ...community].map((item) => item.slug));
  return [...slugs].map((slug) => ({ slug }));
}

export function generateStaticParams() {
  return prerenderedMarketingParams(allStaticParams);
}

export const dynamicParams = true;

interface Props {
  readonly params: Promise<{ readonly slug: string }>;
  readonly searchParams?: Promise<{ effect?: string }>;
}

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { slug } = await params;
  const integration = await getPublicIntegration(slug);

  if (!integration) {
    return {
      title: "Integration Not Found",
    };
  }

  const integrationName = integration.name;
  const categoryLabel =
    integration.category.charAt(0).toUpperCase() +
    integration.category.slice(1);

  return generatePageMetadata({
    title: generateIntegrationTitle(integration),
    description: generateIntegrationDescription(integration),
    path: `/marketplace/${slug}`,
    image: `/api/og/integration?slug=${slug}`,
    keywords: [
      integrationName,
      `AI assistant for ${integrationName}`,
      `automate ${integrationName} with AI`,
      `${integrationName} AI automation`,
      `${integrationName} AI integration`,
      `${integrationName} MCP server`,
      `connect ${integrationName} to AI`,
      "MCP integration",
      "Model Context Protocol",
      `${categoryLabel} AI tools`,
      `${categoryLabel} automation`,
      "GAIA integrations",
    ],
  });
}

export default async function IntegrationPage({ params, searchParams }: Props) {
  const { slug } = await params;
  // Independent fetches — run in parallel to save a round-trip on the happy path.
  const [integration, comparison, { effect }] = await Promise.all([
    getPublicIntegration(slug),
    getComparison(slug),
    searchParams ?? Promise.resolve<{ effect?: string }>({}),
  ]);

  if (!integration) {
    notFound();
  }

  const pageUrl = `${siteConfig.url}/marketplace/${slug}`;
  const categoryLabel =
    integration.category.charAt(0).toUpperCase() +
    integration.category.slice(1);

  // Generate structured data for SEO
  const breadcrumbItems = [
    { name: "Home", url: siteConfig.url },
    { name: "Marketplace", url: `${siteConfig.url}/marketplace` },
    { name: integration.name, url: pageUrl },
  ];

  const breadcrumbSchema = generateBreadcrumbSchema(breadcrumbItems);

  const webPageSchema = generateWebPageSchema(
    `${integration.name} AI Integration - Automate ${integration.name} with AI`,
    `Automate ${integration.name} with GAIA AI assistant. Connect ${integration.name} to your AI-powered workflow with ${integration.toolCount || 0} available tools.`,
    pageUrl,
    breadcrumbItems,
    integration.publishedAt
      ? {
          published: integration.publishedAt,
          modified: integration.publishedAt,
        }
      : undefined,
  );

  const integrationSchema = {
    "@context": "https://schema.org" as const,
    "@type": "SoftwareApplication" as const,
    name: `${integration.name} AI Integration`,
    description: integration.description,
    url: pageUrl,
    applicationCategory: "Integration",
    applicationSubCategory: categoryLabel,
    operatingSystem: "Web",
    offers: generateProOffer(),
    ...(integration.creator?.name && {
      author: generatePersonSchema({ name: integration.creator.name }),
    }),
    ...(integration.toolCount && {
      featureList: integration.tools
        ?.map((t: { name: string }) => t.name.replace(/_/g, " "))
        .join(", "),
    }),
  };

  // Both schemas mirror the stored content the page renders, and are omitted with it.
  const { howItWorks = [], faqs = [] } = integration.content ?? {};
  const contentSchemas = [
    ...(howItWorks.length > 0
      ? [
          generateHowToSchema(
            `How to automate ${integration.name} with GAIA`,
            `Connect ${integration.name} to GAIA and automate it in plain English, no code required.`,
            howItWorks.map((step) => ({ name: step.title, text: step.body })),
          ),
        ]
      : []),
    ...(faqs.length > 0 ? [generateFAQSchema(faqs)] : []),
  ];

  const comparisonSlug =
    comparison && !isRedirectedPath(`/compare/${slug}`) ? slug : undefined;

  // Same-category siblings and related workflows, fetched server-side so
  // crawlers see real links in the SSR HTML instead of client-only orphans.
  // Combos and the alternative guide come from local JSON (no backend).
  const [relatedIntegrations, relatedWorkflows, automateCombos, alternative] =
    await Promise.all([
      getRelatedIntegrations(integration.category, slug),
      getIntegrationWorkflows(integration.integrationId, 4),
      getAutomateCombos(slug),
      getTranslatedAlternative(slug),
    ]);

  const alternativeSlug =
    alternative && !isRedirectedPath(`/alternative-to/${slug}`)
      ? slug
      : undefined;

  const docsGuides =
    MARKETPLACE_DOCS_LINKS[slug] ?? getMarketplaceFallbackGuides();

  // The Effect branch's props: the same integration, related lists, combos,
  // docs guides and cross-link slugs the React detail client receives.
  const detailContent: MarketplaceDetailProps = {
    integration: {
      integrationId: integration.integrationId,
      slug: integration.slug,
      name: integration.name,
      description: integration.description,
      category: integration.category,
      iconUrl: integration.iconUrl ?? null,
      cloneCount: integration.cloneCount ?? 0,
      toolCount: integration.toolCount ?? 0,
      tools: (integration.tools ?? []).map((tool) => ({
        name: tool.name,
        description: tool.description,
      })),
      publishedAt: integration.publishedAt ?? null,
      creator: integration.creator ?? null,
      authType: integration.authType ?? null,
      source: integration.source ?? null,
      content: integration.content ?? null,
    },
    relatedIntegrations,
    relatedWorkflows: relatedWorkflows.map((workflow) => ({
      id: workflow.id,
      slug: workflow.slug,
      title: workflow.title,
      description: workflow.description,
      icon: workflow.icon,
      icon_color: workflow.icon_color,
      steps: workflow.steps.map((step) => ({ category: step.category })),
      creator: workflow.creator,
      total_executions: workflow.total_executions,
    })),
    automateCombos,
    docsGuides,
    comparisonSlug,
    alternativeSlug,
    shareUrl: `${siteConfig.url}/marketplace/${integration.integrationId}`,
  };

  return (
    <>
      <JsonLd
        data={[
          webPageSchema,
          breadcrumbSchema,
          integrationSchema,
          ...contentSchemas,
        ]}
      />
      {effect === "1" && EFFECT_UI_ENABLED ? (
        <EffectMarketingMarketplaceDetailBranch
          apiBaseUrl={API_BASE_URL}
          content={detailContent}
        />
      ) : (
        <IntegrationDetailClient
          integration={integration}
          comparisonSlug={comparisonSlug}
          alternativeSlug={alternativeSlug}
          initialRelatedIntegrations={relatedIntegrations}
          initialRelatedWorkflows={relatedWorkflows}
          automateCombos={automateCombos}
          docsGuides={docsGuides}
        />
      )}
    </>
  );
}

/** Automate combos featuring this tool. The list is _slugs-driven, so
 * consolidated victims never appear — no marker filter needed. */
async function getAutomateCombos(
  slug: string,
): Promise<
  Array<{ slug: string; toolA: string; toolB: string; tagline: string }>
> {
  const combos = await getAllCombos();
  return combos
    .filter((combo) => combo.toolASlug === slug || combo.toolBSlug === slug)
    .slice(0, 6)
    .map((combo) => ({
      slug: combo.slug,
      toolA: combo.toolA,
      toolB: combo.toolB,
      tagline: combo.tagline,
    }));
}

/** Same-category siblings for SSR related-links (excludes the current page). */
async function getRelatedIntegrations(
  category: string,
  slug: string,
): Promise<CommunityIntegration[]> {
  const page = await getCommunityIntegrations({
    category,
    sort: "popular",
    limit: 7,
  });
  return (page?.integrations ?? [])
    .filter((integration) => integration.slug !== slug)
    .slice(0, 6);
}
