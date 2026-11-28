import type { Metadata } from "next";

import { EffectMarketingFAQBranch } from "@/components/effect/EffectMarketingBranch";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import FAQPageClient from "@/features/faq/components/FAQPageClient";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import { getAllFAQs, getFAQSchema } from "@/lib/faq";
import {
  generateBreadcrumbSchema,
  generatePageMetadata,
  generateProductSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";

export const metadata: Metadata = generatePageMetadata({
  title: "Frequently Asked Questions",
  description:
    "Answers to common questions about GAIA: what it does, what it costs, how your data is handled, and which tools and devices it works with.",
  path: "/faq",
  keywords: [
    "GAIA FAQ",
    "Frequently Asked Questions",
    "AI Assistant Questions",
    "GAIA Help",
    "Product Information",
    "Common Questions",
    "Support FAQ",
    "AI Assistant Help",
  ],
});

interface FAQPageProps {
  searchParams: Promise<{ effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export default async function FAQPage({
  searchParams,
}: Readonly<FAQPageProps>) {
  const { effect } = await searchParams;
  const faqs = getAllFAQs();
  const faqSchema = getFAQSchema();
  const webPageSchema = generateWebPageSchema(
    "Frequently Asked Questions",
    "Find answers to common questions about GAIA, your personal AI assistant.",
    `${siteConfig.url}/faq`,
    [
      { name: "Home", url: siteConfig.url },
      { name: "FAQ", url: `${siteConfig.url}/faq` },
    ],
  );
  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    { name: "FAQ", url: `${siteConfig.url}/faq` },
  ]);

  return (
    <>
      <JsonLd
        data={[
          faqSchema,
          webPageSchema,
          breadcrumbSchema,
          generateProductSchema(),
        ]}
      />
      {effect === "1" && EFFECT_UI_ENABLED ? (
        <EffectMarketingFAQBranch apiBaseUrl={API_BASE_URL} faqs={faqs} />
      ) : (
        <>
          <FAQPageClient faqs={faqs} />
          <FinalSection />
        </>
      )}
    </>
  );
}
