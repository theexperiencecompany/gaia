import type { FeatureDetailProps } from "@heygaia/effect-ui/pages/marketing/FeatureDetailPage";
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import type { Thing, WithContext } from "schema-dts";
import { EffectMarketingFeatureDetailBranch } from "@/components/effect/EffectMarketingBranch";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import { FeatureDetailClient } from "@/features/landing/components/features/FeatureDetailClient";
import {
  CATEGORY_COLORS,
  FEATURES,
  type FeatureData,
  getFeatureBySlug,
} from "@/features/landing/data/featuresData";
import { getImageDimensions } from "@/lib/imageDimensions";
import { prerenderedMarketingParams } from "@/lib/selfhost";
import {
  generateBreadcrumbSchema,
  generateFAQSchema,
  generateHowToSchema,
  generatePageMetadata,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";

interface Props {
  params: Promise<{ slug: string; locale: string }>;
  searchParams: Promise<{ effect?: string }>;
}

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

const HERO_WALLPAPER = getImageDimensions(
  "/images/wallpapers/bands_gradient_1.webp",
);

/**
 * The demo interiors this port paints. Every other slug keeps the React page
 * even under `?effect=1`, so a preview never shows an empty demo frame; each
 * demo is ported with its own page in a later slice.
 */
const PORTED_DEMOS: ReadonlySet<string> = new Set(["email"]);

/** The same feature snapshot `FeatureDetailClient` renders, as plain props. */
function toEffectContent(feature: FeatureData): FeatureDetailProps {
  const categoryColor = CATEGORY_COLORS[feature.category];

  return {
    category: feature.category,
    categoryColor: {
      icon: categoryColor.icon,
      bg: categoryColor.bg,
    },
    title: feature.title,
    headline: feature.headline,
    subheadline: feature.subheadline,
    benefits: feature.benefits.map((benefit) => ({
      icon: benefit.icon,
      title: benefit.title,
      description: benefit.description,
    })),
    howItWorks:
      feature.howItWorks === undefined
        ? null
        : feature.howItWorks.map((step) => ({
            number: step.number,
            title: step.title,
            description: step.description,
          })),
    useCases:
      feature.useCases === undefined
        ? null
        : feature.useCases.map((useCase) => ({
            title: useCase.title,
            description: useCase.description,
          })),
    faqs:
      feature.faqs === undefined
        ? null
        : feature.faqs.map((faq) => ({
            question: faq.question,
            answer: faq.answer,
          })),
    related: (feature.relatedSlugs ?? []).flatMap((slug) => {
      const related = getFeatureBySlug(slug);
      if (related === undefined) return [];
      const color = CATEGORY_COLORS[related.category];
      return [
        {
          slug: related.slug,
          title: related.title,
          tagline: related.tagline,
          icon: related.icon,
          iconColor: color.icon,
          iconBg: color.bg,
        },
      ];
    }),
    demoComponent: feature.demoComponent,
    hero: {
      src: "/images/wallpapers/bands_gradient_1.webp",
      width: HERO_WALLPAPER.width,
      height: HERO_WALLPAPER.height,
    },
  };
}

async function allStaticParams() {
  return FEATURES.map((f) => ({ slug: f.slug }));
}

export function generateStaticParams() {
  return prerenderedMarketingParams(allStaticParams);
}

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { slug } = await params;
  const feature = getFeatureBySlug(slug);
  if (!feature) return {};

  return generatePageMetadata({
    title: feature.metaTitle,
    description: feature.subheadline,
    path: `/features/${slug}`,
    keywords: [
      feature.title,
      `GAIA ${feature.title}`,
      `AI ${feature.title}`,
      feature.category,
      `${feature.category} AI`,
      feature.tagline,
      "GAIA features",
      "AI assistant features",
      "personal AI",
      "productivity AI",
    ],
  });
}

export default async function FeatureDetailPage({
  params,
  searchParams,
}: Props) {
  const { slug } = await params;
  const { effect } = await searchParams;
  const feature = getFeatureBySlug(slug);
  if (!feature) notFound();

  const pageUrl = `${siteConfig.url}/features/${slug}`;

  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    { name: "Features", url: `${siteConfig.url}/features` },
    { name: feature.title, url: pageUrl },
  ]);

  const webPageSchema = generateWebPageSchema(
    `${feature.title}: GAIA`,
    feature.subheadline,
    pageUrl,
    [
      { name: "Home", url: siteConfig.url },
      { name: "Features", url: `${siteConfig.url}/features` },
      { name: feature.title, url: pageUrl },
    ],
  );

  const schemas: WithContext<Thing>[] = [breadcrumbSchema, webPageSchema];

  if (feature.faqs) {
    schemas.push(generateFAQSchema([...feature.faqs]));
  }

  if (feature.howItWorks) {
    schemas.push(
      generateHowToSchema(
        `How to use ${feature.title} in GAIA`,
        feature.subheadline,
        feature.howItWorks.map((step) => ({
          name: step.title,
          text: step.description,
        })),
      ),
    );
  }

  return (
    <>
      <JsonLd data={schemas} />
      {effect === "1" &&
      EFFECT_UI_ENABLED &&
      PORTED_DEMOS.has(feature.demoComponent) ? (
        <EffectMarketingFeatureDetailBranch
          apiBaseUrl={API_BASE_URL}
          content={toEffectContent(feature)}
        />
      ) : (
        <FeatureDetailClient feature={feature} />
      )}
    </>
  );
}
