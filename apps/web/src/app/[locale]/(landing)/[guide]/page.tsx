import "../../../styles/content.css";
import GuideLanding from "@/components/seo/GuideLanding";
import { generateGuideMetadata } from "@/components/seo/guideLandingMetadata";
import { getAllGuideSlugs } from "@/features/guides/data/guidesData";
import { prerenderedMarketingParams } from "@/lib/selfhost";

interface PageProps {
  readonly params: Promise<{ readonly guide: string }>;
}

async function allStaticParams() {
  return (await getAllGuideSlugs()).map((guide) => ({ guide }));
}

export function generateStaticParams() {
  return prerenderedMarketingParams(allStaticParams);
}

export const dynamicParams = false;

export async function generateMetadata({ params }: PageProps) {
  return generateGuideMetadata((await params).guide);
}

export default async function GuidePage({ params }: PageProps) {
  return <GuideLanding slug={(await params).guide} />;
}
