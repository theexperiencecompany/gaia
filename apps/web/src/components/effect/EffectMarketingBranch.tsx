"use client";

import type { FaqItem } from "@heygaia/effect-ui/pages/marketing/FAQPage";
import dynamic from "next/dynamic";
import type { Tool } from "@/data/tools";
import FinalSection from "@/features/landing/components/sections/FinalSection";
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

export function EffectMarketingPrivacyBranch({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  return <EffectMarketingPrivacyPage apiBaseUrl={apiBaseUrl} />;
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
