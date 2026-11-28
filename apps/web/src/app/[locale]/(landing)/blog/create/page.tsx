import type { Metadata } from "next";

import { EffectMarketingBlogCreateBranch } from "@/components/effect/EffectListingBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import CreateBlogPage from "@/features/blog/components/CreateBlogPage";
import { generatePageMetadata } from "@/lib/seo";

export const metadata: Metadata = generatePageMetadata({
  title: "Create Blog Post",
  description: "Create a new blog post for GAIA",
  path: "/blog/create",
  noIndex: true,
});

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

interface PageProps {
  readonly searchParams: Promise<{ effect?: string }>;
}

export default async function BlogCreatePage({ searchParams }: PageProps) {
  const { effect } = await searchParams;

  if (effect === "1" && EFFECT_UI_ENABLED) {
    return <EffectMarketingBlogCreateBranch apiBaseUrl={API_BASE_URL} />;
  }

  return <CreateBlogPage />;
}
