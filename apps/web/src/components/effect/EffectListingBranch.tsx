"use client";

import type { CompareCategoryProps } from "@heygaia/effect-ui/pages/marketing/CompareCategoryPage";
import type { MarketplaceDirectoryPageProps } from "@heygaia/effect-ui/pages/marketing/MarketplaceDirectoryPage";
import dynamic from "next/dynamic";
import FinalSection from "@/features/landing/components/sections/FinalSection";

/**
 * The `?effect=1` branches for the listing routes. They load their Effect chunk
 * only when the branch renders, and keep the React chrome the React page owns:
 * `FinalSection` on the two pages that paint it, and the marketplace route's
 * own two wrapper boxes.
 */

const EffectMarketingCompareCategoryPage = dynamic(
  () =>
    import("./pages/EffectMarketingCompareCategoryPage").then(
      (module) => module.EffectMarketingCompareCategoryPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingMarketplaceDirectoryPage = dynamic(
  () =>
    import("./pages/EffectMarketingMarketplaceDirectoryPage").then(
      (module) => module.EffectMarketingMarketplaceDirectoryPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingBlogCreatePage = dynamic(
  () =>
    import("./pages/EffectMarketingBlogCreatePage").then(
      (module) => module.EffectMarketingBlogCreatePage,
    ),
  { ssr: false, loading: () => null },
);

/** The category page is the ported hub; `FinalSection` stays React below it. */
export function EffectMarketingCompareCategoryBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: CompareCategoryProps;
}) {
  return (
    <>
      <EffectMarketingCompareCategoryPage
        apiBaseUrl={apiBaseUrl}
        content={content}
      />
      <FinalSection />
    </>
  );
}

/**
 * The directory section is the ported page; the route keeps the page's own two
 * wrapper boxes and `FinalSection`, so both branches share one content box.
 */
export function EffectMarketingMarketplaceDirectoryBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: MarketplaceDirectoryPageProps;
}) {
  return (
    <div className="min-h-screen pt-16 pb-16">
      <div className="relative z-1 mx-auto mt-10 max-w-7xl px-6">
        <EffectMarketingMarketplaceDirectoryPage
          apiBaseUrl={apiBaseUrl}
          content={content}
        />
      </div>
      <FinalSection />
    </div>
  );
}

/** The form page has no `FinalSection`; the landing shell supplies the rest. */
export function EffectMarketingBlogCreateBranch({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  return <EffectMarketingBlogCreatePage apiBaseUrl={apiBaseUrl} />;
}
