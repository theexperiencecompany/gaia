import type { FeaturesProps } from "@heygaia/effect-ui/pages/marketing/FeaturesPage";
import type { Metadata } from "next";
import { EffectMarketingFeaturesBranch } from "@/components/effect/EffectMarketingBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import { FeaturesAtAGlance } from "@/features/landing/components/features/FeaturesAtAGlance";
import { FeaturesGrid } from "@/features/landing/components/features/FeaturesGrid";
import {
  CAPABILITY_GROUPS,
  LIMITS,
} from "@/features/landing/data/featuresAtAGlance";
import {
  CATEGORY_COLORS,
  FEATURE_CATEGORIES,
  getFeaturesByCategory,
} from "@/features/landing/data/featuresData";
import { ADVERTISED_PRO_MONTHLY_PRICE } from "@/features/pricing/advertisedPrice";
import { generatePageMetadata } from "@/lib/seo";

export const metadata: Metadata = generatePageMetadata({
  title: "Features: Email, Calendar, Tasks, Workflows and Memory",
  description:
    "Every GAIA feature in one list: email triage, calendar, todos, plain-English workflows, memory, MCP, WhatsApp, Telegram, Slack and the desktop app.",
  path: "/features",
});

interface FeaturesPageProps {
  searchParams: Promise<{ effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

/**
 * The Effect branch's catalogue, derived from the same modules `FeaturesGrid`
 * and `FeaturesAtAGlance` read, so the two routes cannot drift.
 */
const FEATURES_CONTENT: FeaturesProps = {
  categories: FEATURE_CATEGORIES.map((category) => ({
    name: category,
    iconColor: CATEGORY_COLORS[category].icon,
    iconBg: CATEGORY_COLORS[category].bg,
    features: getFeaturesByCategory(category).map((feature) => ({
      slug: feature.slug,
      icon: feature.icon,
      title: feature.title,
      tagline: feature.tagline,
    })),
  })),
  groups: CAPABILITY_GROUPS,
  limits: LIMITS,
  proMonthlyPrice: ADVERTISED_PRO_MONTHLY_PRICE,
};

export default async function FeaturesPage({
  searchParams,
}: Readonly<FeaturesPageProps>) {
  const { effect } = await searchParams;

  return effect === "1" && EFFECT_UI_ENABLED ? (
    <EffectMarketingFeaturesBranch
      apiBaseUrl={API_BASE_URL}
      content={FEATURES_CONTENT}
    />
  ) : (
    <FeaturesGrid>
      <FeaturesAtAGlance />
    </FeaturesGrid>
  );
}
