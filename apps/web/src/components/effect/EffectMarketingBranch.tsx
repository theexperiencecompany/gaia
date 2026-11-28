"use client";

import type { FaqItem } from "@heygaia/effect-ui/pages/marketing/FAQPage";
import type { FeaturesProps } from "@heygaia/effect-ui/pages/marketing/FeaturesPage";
import dynamic from "next/dynamic";
import type { Tool } from "@/data/tools";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import { EffectMarketingFeaturesPage as StaticFeaturesPage } from "./pages/EffectMarketingFeaturesPage";
import type { MarketingPlan } from "./pages/EffectMarketingPricingPage";
import type { ThanksToolMetadata } from "./pages/EffectMarketingThanksPage";

/** Loads each Effect UI chunk only when the ?effect=1 branch renders. */
const EffectMarketingPrivacyPage = dynamic(
  () =>
    import("./pages/EffectMarketingPrivacyPage").then(
      (module) => module.EffectMarketingPrivacyPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingTermsPage = dynamic(
  () =>
    import("./pages/EffectMarketingTermsPage").then(
      (module) => module.EffectMarketingTermsPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingFAQPage = dynamic(
  () =>
    import("./pages/EffectMarketingFAQPage").then(
      (module) => module.EffectMarketingFAQPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingThanksPage = dynamic(
  () =>
    import("./pages/EffectMarketingThanksPage").then(
      (module) => module.EffectMarketingThanksPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingPricingPage = dynamic(
  () =>
    import("./pages/EffectMarketingPricingPage").then(
      (module) => module.EffectMarketingPricingPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingContactPage = dynamic(
  () =>
    import("./pages/EffectMarketingContactPage").then(
      (module) => module.EffectMarketingContactPage,
    ),
  { ssr: false, loading: () => null },
);

export function EffectMarketingPrivacyBranch({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  return <EffectMarketingPrivacyPage apiBaseUrl={apiBaseUrl} />;
}

/**
 * The feature grid is the ported page; FinalSection is shared landing chrome
 * that keeps its React scroll animation and image optimizer output.
 */
export function EffectMarketingFeaturesBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: FeaturesProps;
}) {
  return (
    <>
      <StaticFeaturesPage apiBaseUrl={apiBaseUrl} content={content} />
      <FinalSection />
    </>
  );
}

export function EffectMarketingTermsBranch({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  return <EffectMarketingTermsPage apiBaseUrl={apiBaseUrl} />;
}

/**
 * The FAQ's accordion is the ported page; FinalSection is shared landing
 * chrome that keeps its React scroll animation and image optimizer output.
 */
export function EffectMarketingFAQBranch({
  apiBaseUrl,
  faqs,
}: {
  apiBaseUrl: string;
  faqs: readonly FaqItem[];
}) {
  return (
    <>
      <EffectMarketingFAQPage apiBaseUrl={apiBaseUrl} faqs={faqs} />
      <FinalSection />
    </>
  );
}

export function EffectMarketingThanksBranch({
  apiBaseUrl,
  tools,
  categories,
  metadata,
}: {
  apiBaseUrl: string;
  tools: readonly Tool[];
  categories: readonly string[];
  metadata: Record<string, ThanksToolMetadata>;
}) {
  return (
    <EffectMarketingThanksPage
      apiBaseUrl={apiBaseUrl}
      tools={tools}
      categories={categories}
      metadata={metadata}
    />
  );
}

/**
 * Pricing keeps the React page's own root box: the Effect page renders the
 * wallpaper and content as its children, and FinalSection stays React below
 * them, so the route's DOM and the parity harness's selector match both
 * branches.
 */
export function EffectMarketingPricingBranch({
  apiBaseUrl,
  plans,
  faqs,
  advertisedMonthly,
}: {
  apiBaseUrl: string;
  plans: readonly MarketingPlan[];
  faqs: readonly FaqItem[];
  advertisedMonthly: { readonly amount: number; readonly currency: string };
}) {
  return (
    <div className="relative flex min-h-screen w-full flex-col items-center justify-center pt-24 sm:pt-[30vh] lg:pt-[35vh]">
      <EffectMarketingPricingPage
        apiBaseUrl={apiBaseUrl}
        plans={plans}
        faqs={faqs}
        advertisedMonthly={advertisedMonthly}
      />
      <div className="w-full -mb-16 lg:-mb-20">
        <FinalSection />
      </div>
    </div>
  );
}

/**
 * The contact page's form is the ported page; the landing shell, its nav and
 * footer stay React. The route's `?type=`, `?title=` and `?description=`
 * presets and the public Turnstile key are handed over as props, the same
 * values the React form reads.
 */
export function EffectMarketingContactBranch({
  apiBaseUrl,
  turnstileSiteKey,
  initialType,
  initialTitle,
  initialDescription,
}: {
  apiBaseUrl: string;
  turnstileSiteKey: string;
  initialType: string;
  initialTitle: string;
  initialDescription: string;
}) {
  return (
    <EffectMarketingContactPage
      apiBaseUrl={apiBaseUrl}
      turnstileSiteKey={turnstileSiteKey}
      initialType={initialType}
      initialTitle={initialTitle}
      initialDescription={initialDescription}
    />
  );
}
