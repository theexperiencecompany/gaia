import "../../../styles/directory.css";
import type { Metadata } from "next";

import JsonLd from "@/components/seo/JsonLd";
import { LinkButton } from "@/components/shared/LinkButton";
import { PageGaia } from "@/components/shared/PageGaia";
import { MarketplaceDirectory } from "@/features/integrations/components/MarketplaceDirectory";
import { marketplaceDirectoryPages } from "@/features/integrations/lib/marketplaceDirectoryPages";
import { marketplacePath } from "@/features/integrations/lib/marketplaceSlug";
import {
  getAllCommunityIntegrations,
  getNativeIntegrations,
  getWrittenPages,
} from "@/features/integrations/lib/serverMarketplaceApi";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import {
  generateBreadcrumbSchema,
  generateItemListSchema,
  generatePageMetadata,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";
import { MarketplaceBrowser } from "./client";

const PAGE_TITLE = "AI Integration Marketplace: Connect Your Tools to GAIA";
const PAGE_DESCRIPTION =
  "Browse AI integrations and MCP servers for Gmail, Slack, Notion, GitHub, and more. Connect a tool to GAIA and automate it in plain English.";

export const metadata: Metadata = generatePageMetadata({
  title: PAGE_TITLE,
  description: PAGE_DESCRIPTION,
  path: "/marketplace",
  card: { title: "Integrations for your apps", pose: "plug" },
  markdown: true,
  keywords: [
    "AI integration marketplace",
    "MCP integrations",
    "AI integrations",
    "automate tools with AI",
    "AI assistant integrations",
    "connect apps to AI",
    "MCP servers",
    "AI automation tools",
    "productivity AI integrations",
    "GAIA integrations",
    "AI-powered workflow integrations",
    "community integrations",
  ],
});

const ADD_YOUR_OWN_URL =
  "https://docs.heygaia.io/guides/adding-mcp-integrations";
const TOP_INTEGRATIONS_IN_SCHEMA = 10;

export default async function MarketplacePage() {
  const [native, community, written] = await Promise.all([
    getNativeIntegrations(),
    getAllCommunityIntegrations(),
    getWrittenPages(),
  ]);
  const directoryPages = marketplaceDirectoryPages(native, community, written);
  const webPageSchema = generateWebPageSchema(
    PAGE_TITLE,
    PAGE_DESCRIPTION,
    `${siteConfig.url}/marketplace`,
    [
      { name: "Home", url: siteConfig.url },
      { name: "Marketplace", url: `${siteConfig.url}/marketplace` },
    ],
  );
  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    { name: "Marketplace", url: `${siteConfig.url}/marketplace` },
  ]);
  // Popular-first, so the ItemList names the integrations people actually use.
  const topIntegrations = community.slice(0, TOP_INTEGRATIONS_IN_SCHEMA);
  const itemListSchema =
    topIntegrations.length > 0
      ? generateItemListSchema(
          topIntegrations.map((integration) => ({
            name: `${integration.name} AI Integration`,
            url: `${siteConfig.url}${marketplacePath(integration.slug)}`,
          })),
        )
      : null;

  return (
    <>
      {/* No FAQPage schema here: this list page renders no visible FAQs,
          and FAQ rich results require the questions to be on the page. */}
      <JsonLd
        data={
          itemListSchema
            ? [webPageSchema, breadcrumbSchema, itemListSchema]
            : [webPageSchema, breadcrumbSchema]
        }
      />
      <div className="pt-32">
        <div className="mx-auto max-w-6xl px-3 sm:px-6">
          <header className="mb-10 text-center">
            <PageGaia pose="research" />
            <h1 className="title-page mb-4">Integration Marketplace</h1>
            <p className="mx-auto max-w-2xl text-lg text-ink-muted">
              Discover and automate your favorite tools with AI. Browse
              community-built MCP integrations to connect Gmail, Slack, Notion,
              GitHub, and many more services to your AI assistant.
            </p>
          </header>
          <MarketplaceBrowser integrations={[...native, ...community]} />
          <aside className="mt-16 flex flex-col items-start justify-between gap-6 rounded-5xl bg-panel p-6 sm:flex-row sm:items-center sm:p-9">
            <p className="max-w-xl text-pretty text-xl leading-snug font-semibold tracking-tight text-ink-faint">
              <span className="text-ink-strong">Missing your app?</span> Nearly
              anything with an MCP server can be connected, and you can publish
              it for others.
            </p>
            <LinkButton
              href={ADD_YOUR_OWN_URL}
              target="_blank"
              rel="noopener noreferrer"
              size="lg"
              variant="default-soft"
            >
              Learn how
            </LinkButton>
          </aside>
          {directoryPages[0] && (
            <MarketplaceDirectory
              hubPage={directoryPages[0]}
              totalPages={directoryPages.length}
            />
          )}
        </div>
        <FinalSection />
      </div>
    </>
  );
}
