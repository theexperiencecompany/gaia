import type { Metadata } from "next";

import { EffectMarketingOpenSourceBranch } from "@/components/effect/EffectMarketingBranch";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import {
  generateBreadcrumbSchema,
  generateFAQSchema,
  generateHowToSchema,
  generatePageMetadata,
  generateProductSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";
import OpenSourceAIClient from "./OpenSourceAIClient";
import { OPEN_SOURCE_FAQS, SELF_HOST_STEPS } from "./openSourceContent";

const PAGE_TITLE = "Self-Hosted AI Assistant: Source-Available, on Your Server";
const PAGE_DESCRIPTION =
  "Looking for an open source AI assistant? GAIA's code is public under PolyForm Noncommercial, so you can self-host it for personal use. See the Docker setup.";

export const metadata: Metadata = generatePageMetadata({
  title: PAGE_TITLE,
  description: PAGE_DESCRIPTION,
  path: "/open-source-ai-assistant",
  keywords: [
    "open source AI assistant",
    "self-hosted AI assistant",
    "open source personal AI",
    "self-hosted productivity app",
    "open source AI agent",
    "privacy-first AI assistant",
    "FOSS AI assistant",
    "AI assistant self-host",
    "open source ChatGPT alternative",
    "self-hosted ChatGPT alternative",
  ],
});

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

interface OpenSourceAIAssistantPageProps {
  readonly searchParams: Promise<{ effect?: string }>;
}

/**
 * The `?effect=1` preview keeps the page's JSON-LD and its own server-rendered
 * `<header>` and swaps the client below it for the ported sections; the port
 * owns the same `w-full` wrapper and FinalSection.
 */
export default async function OpenSourceAIAssistantPage({
  searchParams,
}: OpenSourceAIAssistantPageProps) {
  const webPageSchema = generateWebPageSchema(
    PAGE_TITLE,
    PAGE_DESCRIPTION,
    `${siteConfig.url}/open-source-ai-assistant`,
    [
      { name: "Home", url: siteConfig.url },
      {
        name: "Self-Hosted AI Assistant",
        url: `${siteConfig.url}/open-source-ai-assistant`,
      },
    ],
  );

  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    {
      name: "Self-Hosted AI Assistant",
      url: `${siteConfig.url}/open-source-ai-assistant`,
    },
  ]);

  const howToSchema = generateHowToSchema(
    "How to Self-Host the GAIA AI Assistant",
    "Deploy GAIA on your own server in three steps with the GAIA CLI and Docker.",
    SELF_HOST_STEPS,
  );

  const faqSchema = generateFAQSchema(OPEN_SOURCE_FAQS);

  // Read last, and only with the flag on, so a production build never touches
  // `searchParams` and the route keeps its static prerender.
  let effectPreview = false;
  if (EFFECT_UI_ENABLED) {
    const { effect } = await searchParams;
    effectPreview = effect === "1";
  }

  return (
    <>
      <JsonLd
        data={[
          webPageSchema,
          breadcrumbSchema,
          howToSchema,
          faqSchema,
          generateProductSchema(),
        ]}
      />
      <header className="mx-auto max-w-5xl px-6 pt-36 text-center">
        <h1 className="mb-4 font-serif text-5xl font-normal text-white md:text-6xl">
          Self-Hosted AI Assistant, Source Code Included
        </h1>
        <p className="mx-auto max-w-2xl text-xl text-zinc-400">
          Looking for an open source AI assistant you can run yourself? GAIA's
          full source is public under the PolyForm Noncommercial license, so you
          can self-host it free for personal use. It manages your email,
          calendar, tasks and workflows from databases on your own server.
        </p>
      </header>
      {effectPreview ? (
        <EffectMarketingOpenSourceBranch apiBaseUrl={API_BASE_URL} />
      ) : (
        <OpenSourceAIClient />
      )}
    </>
  );
}
