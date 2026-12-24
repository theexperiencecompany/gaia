import { AI_INTELLIGENCE_FEATURES } from "./features/aiIntelligence";
import { AUTOMATION_FEATURES } from "./features/automation";
import { INTEGRATIONS_FEATURES } from "./features/integrations";
import { MULTI_PLATFORM_FEATURES } from "./features/multiPlatform";
import { PRODUCTIVITY_FEATURES } from "./features/productivity";
import type { FeatureCategory, FeatureData } from "./featuresData.types";

export type { FeatureCategory, FeatureData } from "./featuresData.types";

export const FEATURE_CATEGORIES: FeatureCategory[] = [
  "AI Intelligence",
  "Productivity",
  "Automation",
  "Integrations",
  "Multi-Platform",
];

export const CATEGORY_COLORS: Record<
  FeatureCategory,
  { icon: string; bg: string }
> = {
  "AI Intelligence": { icon: "text-tag-violet", bg: "bg-tag-violet-soft" },
  Productivity: { icon: "text-tag-green", bg: "bg-tag-green-soft" },
  Automation: { icon: "text-tag-orange", bg: "bg-tag-orange-soft" },
  Integrations: { icon: "text-tag-blue", bg: "bg-tag-blue-soft" },
  "Multi-Platform": { icon: "text-tag-pink", bg: "bg-tag-pink-soft" },
};

export const FEATURES: FeatureData[] = [
  ...AI_INTELLIGENCE_FEATURES,
  ...PRODUCTIVITY_FEATURES,
  ...AUTOMATION_FEATURES,
  ...INTEGRATIONS_FEATURES,
  ...MULTI_PLATFORM_FEATURES,
];

export function getFeatureBySlug(slug: string): FeatureData | undefined {
  return FEATURES.find((f) => f.slug === slug);
}

export function getFeaturesByCategory(
  category: FeatureCategory,
): FeatureData[] {
  return FEATURES.filter((f) => f.category === category);
}
