import "../../../styles/marketing.css";
import type { Metadata } from "next";

import JsonLd from "@/components/seo/JsonLd";
import PricingPage from "@/features/pricing/components/PricingPage";
import { getPlansServer } from "@/features/pricing/lib/serverPricingApi";
import { faqData } from "@/lib/faq";
import { pricingFAQs } from "@/lib/page-faqs";
import {
  generateBreadcrumbSchema,
  generateFAQSchema,
  generatePageMetadata,
  generateProductSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";

export const metadata: Metadata = generatePageMetadata({
  title: "GAIA Pricing: Pro Plan, Monthly or Yearly",
  description:
    "Hosted GAIA is one paid Pro plan, billed monthly or yearly, with Enterprise for teams. GAIA is open source, so self-hosting is free. See what each includes.",
  path: "/pricing",
  card: { title: "$1 a day to never do busywork again", pose: "card" },
  markdown: true,
  keywords: [
    "GAIA Pricing",
    "AI Assistant Pricing",
    "Subscription Plans",
    "Monthly Plan",
    "Yearly Plan",
    "Pricing Comparison",
    "Affordable AI",
  ],
});

export const revalidate = 86400; // Revalidate every 24 hours (ISR)

export default async function Pricing() {
  const productSchema = generateProductSchema();
  const webPageSchema = generateWebPageSchema(
    "Pricing",
    "Compare GAIA's pricing plans and find the best AI assistant plan for your needs.",
    `${siteConfig.url}/pricing`,
    [
      { name: "Home", url: siteConfig.url },
      { name: "Pricing", url: `${siteConfig.url}/pricing` },
    ],
  );
  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    { name: "Pricing", url: `${siteConfig.url}/pricing` },
  ]);

  const combinedFaqSchema = generateFAQSchema([...pricingFAQs, ...faqData]);

  const initialPlans = await getPlansServer();

  return (
    <>
      <JsonLd
        data={[
          productSchema,
          webPageSchema,
          breadcrumbSchema,
          combinedFaqSchema,
        ]}
      />
      <PricingPage initialPlans={initialPlans} />
    </>
  );
}
