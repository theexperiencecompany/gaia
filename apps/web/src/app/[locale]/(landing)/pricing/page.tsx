import type { Metadata } from "next";

import { EffectMarketingPricingBranch } from "@/components/effect/EffectMarketingBranch";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import { ADVERTISED_PRO_MONTHLY } from "@/features/pricing/advertisedPrice";
import type { Plan } from "@/features/pricing/api/pricingApi";
import PricingPage from "@/features/pricing/components/PricingPage";
import { getPlansServer } from "@/features/pricing/lib/serverPricingApi";
import { faqData, getAllFAQs } from "@/lib/faq";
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
    "Hosted GAIA is one paid Pro plan, billed monthly or yearly, with Enterprise for teams. Self-hosting is free for non-commercial use. See what each includes.",
  path: "/pricing",
  image: "/api/og/pricing",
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

interface PricingRouteProps {
  searchParams: Promise<{ effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export default async function Pricing({
  searchParams,
}: Readonly<PricingRouteProps>) {
  const { effect } = await searchParams;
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

  // Fetch the catalogue once so the React fallback and the ?effect=1 preview
  // render the same snapshot.
  let initialPlans: Plan[] = [];
  try {
    initialPlans = await getPlansServer();
  } catch (error) {
    console.error("Failed to fetch plans server-side:", error);
    // Component will fallback to client-side fetching
  }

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
      {effect === "1" && EFFECT_UI_ENABLED ? (
        <EffectMarketingPricingBranch
          apiBaseUrl={API_BASE_URL}
          plans={initialPlans}
          faqs={getAllFAQs()}
          advertisedMonthly={ADVERTISED_PRO_MONTHLY}
        />
      ) : (
        <PricingPage initialPlans={initialPlans} />
      )}
    </>
  );
}
