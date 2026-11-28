import { EffectMarketingGuideLandingBranch } from "@/components/effect/EffectMarketingBranch";
import GuideLanding from "@/components/seo/GuideLanding";
import { generateGuideMetadata } from "@/components/seo/guideLandingMetadata";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import { getGuide } from "@/features/guides/data/guidesData";
import {
  generateBreadcrumbSchema,
  generateFAQSchema,
  generateHowToSchema,
  generateProductSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";

const SLUG = "how-to-use-ai-as-a-personal-assistant";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export function generateMetadata() {
  return generateGuideMetadata(SLUG);
}

/**
 * The `?effect=1` preview reads `searchParams` last and only when the flag is
 * on, so a production build never touches it. `GuideLanding` loads the same
 * `public/data/guides/{slug}.json` the port renders, and the preview repeats
 * the structured data the React page emits, so both branches read one source of
 * truth.
 */
export default async function HowToUseAiAsPersonalAssistantPage({
  searchParams,
}: {
  searchParams: Promise<{ effect?: string }>;
}) {
  if (EFFECT_UI_ENABLED) {
    const { effect } = await searchParams;
    if (effect === "1") {
      const guide = await getGuide(SLUG);
      const pageUrl = `${siteConfig.url}/${guide.slug}`;
      const breadcrumbs = [
        { name: "Home", url: siteConfig.url },
        { name: guide.breadcrumbName, url: pageUrl },
      ];

      return (
        <>
          <JsonLd
            data={[
              generateWebPageSchema(
                guide.metaTitle,
                guide.metaDescription,
                pageUrl,
                breadcrumbs,
              ),
              generateBreadcrumbSchema(breadcrumbs),
              generateFAQSchema(guide.faqs),
              generateProductSchema(),
              ...(guide.steps
                ? [
                    generateHowToSchema(
                      guide.steps.heading,
                      guide.metaDescription,
                      [...guide.steps.items],
                    ),
                  ]
                : []),
            ]}
          />
          <EffectMarketingGuideLandingBranch
            apiBaseUrl={API_BASE_URL}
            guide={guide}
          />
        </>
      );
    }
  }

  return <GuideLanding slug={SLUG} />;
}
