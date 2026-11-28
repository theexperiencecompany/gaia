import type { Metadata } from "next";

import { EffectMarketingThanksBranch } from "@/components/effect/EffectMarketingBranch";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import { toolCategories, tools } from "@/data/tools";
import Thanks from "@/features/thanks/components/Thanks";
import {
  generateBreadcrumbSchema,
  generatePageMetadata,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";
import { getServerApiBaseUrl } from "@/lib/serverApiBaseUrl";

interface ToolMetadata {
  title: string | null;
  description: string | null;
  favicon: string | null;
  website_name: string | null;
  website_image: string | null;
  url: string;
}

export const metadata: Metadata = generatePageMetadata({
  title: "Tools We Love: The Open-Source Projects Behind GAIA",
  description:
    "The open-source projects and tools GAIA is built on, and the communities and maintainers behind them. A thank-you list from the GAIA team.",
  path: "/thanks",
  keywords: [
    "open source",
    "developer tools",
    "software tools",
    "GAIA stack",
    "tech stack",
    "developer ecosystem",
    "open source community",
    "software infrastructure",
  ],
});

async function fetchToolsMetadata(): Promise<Record<string, ToolMetadata>> {
  const logPrefix = "[Thanks Page]";

  try {
    const apiUrl = getServerApiBaseUrl();
    if (!apiUrl) {
      console.error(`
╔════════════════════════════════════════════════════════════════╗
║  ${logPrefix} ERROR: API base URL not configured               ║
║  NEXT_PUBLIC_API_BASE_URL environment variable is missing      ║
║  Tool metadata will not be fetched                             ║
╚════════════════════════════════════════════════════════════════╝
      `);
      return {};
    }

    const urls = tools.map((tool) => tool.url);
    const response = await fetch(`${apiUrl}/fetch-url-metadata`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ urls }),
      next: { revalidate: 2592000 }, // Revalidate once per month (30 days)
    });

    if (!response.ok) {
      console.error(`
╔════════════════════════════════════════════════════════════════╗
║  ${logPrefix} ERROR: Failed to fetch tool metadata             ║
║  API URL: ${apiUrl}
║  Status: ${response.status} ${response.statusText}
║  Tool icons and images will not be displayed                   ║
╚════════════════════════════════════════════════════════════════╝
      `);
      return {};
    }

    const data = (await response.json()) as {
      results?: Record<string, ToolMetadata>;
    };
    const _resultCount = Object.keys(data.results ?? {}).length;
    return data.results ?? {};
  } catch (error) {
    console.error(`
╔════════════════════════════════════════════════════════════════╗
║  ${logPrefix} ERROR: Exception while fetching tool metadata    ║
║  API URL: ${getServerApiBaseUrl() || "NOT SET"}
║  Error: ${error instanceof Error ? error.message : String(error)}
║  Tool icons and images will not be displayed                   ║
╚════════════════════════════════════════════════════════════════╝
    `);
    return {};
  }
}

interface ThanksPageProps {
  searchParams: Promise<{ effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export default async function ThanksPage({
  searchParams,
}: Readonly<ThanksPageProps>) {
  const { effect } = await searchParams;
  const toolsMetadata = await fetchToolsMetadata();
  const webPageSchema = generateWebPageSchema(
    "Tools We Love",
    "Discover the incredible open-source projects and tools that power GAIA.",
    `${siteConfig.url}/thanks`,
    [
      { name: "Home", url: siteConfig.url },
      { name: "Tools We Love", url: `${siteConfig.url}/thanks` },
    ],
  );
  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    { name: "Tools We Love", url: `${siteConfig.url}/thanks` },
  ]);

  return (
    <>
      <JsonLd data={[webPageSchema, breadcrumbSchema]} />
      {effect === "1" && EFFECT_UI_ENABLED ? (
        <EffectMarketingThanksBranch
          apiBaseUrl={API_BASE_URL}
          tools={tools}
          categories={toolCategories}
          metadata={toolsMetadata}
        />
      ) : (
        <Thanks toolsMetadata={toolsMetadata} />
      )}
    </>
  );
}
