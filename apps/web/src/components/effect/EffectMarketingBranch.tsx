"use client";

import type { AlternativeDetailProps } from "@heygaia/effect-ui/pages/marketing/AlternativeDetailPage";
import type { AlternativesPageProps } from "@heygaia/effect-ui/pages/marketing/AlternativesPage";
import type {
  AutomateAppProps,
  AutomateDetailProps,
} from "@heygaia/effect-ui/pages/marketing/AutomateDetailPage";
import type { AutomateProps } from "@heygaia/effect-ui/pages/marketing/AutomatePage";
import type { BestAssistantHubProps } from "@heygaia/effect-ui/pages/marketing/BestAssistantHubPage";
import type { BlogDetailProps } from "@heygaia/effect-ui/pages/marketing/BlogDetailPage";
import type { BlogProps } from "@heygaia/effect-ui/pages/marketing/BlogPage";
import type { CompareDetailProps } from "@heygaia/effect-ui/pages/marketing/CompareDetailPage";
import type { ComparePageProps } from "@heygaia/effect-ui/pages/marketing/ComparePage";
import type { FaqItem } from "@heygaia/effect-ui/pages/marketing/FAQPage";
import type { FeatureDetailProps } from "@heygaia/effect-ui/pages/marketing/FeatureDetailPage";
import type { FeaturesProps } from "@heygaia/effect-ui/pages/marketing/FeaturesPage";
import type { GuideData } from "@heygaia/effect-ui/pages/marketing/GuideLandingPage";
import type { HomeProps } from "@heygaia/effect-ui/pages/marketing/HomePage";
import type { LearnDetailProps } from "@heygaia/effect-ui/pages/marketing/LearnDetailPage";
import type {
  LearnCategoryProps,
  LearnProps,
} from "@heygaia/effect-ui/pages/marketing/LearnPage";
import type { MarketplaceDetailProps } from "@heygaia/effect-ui/pages/marketing/MarketplaceDetailPage";
import type { MarketplaceProps } from "@heygaia/effect-ui/pages/marketing/MarketplacePage";
import type { PersonaDetailProps } from "@heygaia/effect-ui/pages/marketing/PersonaDetailPage";
import type { PersonasPageProps } from "@heygaia/effect-ui/pages/marketing/PersonasPage";
import type { UseCaseDetailProps } from "@heygaia/effect-ui/pages/marketing/UseCaseDetailPage";
import type { UseCasesPageProps } from "@heygaia/effect-ui/pages/marketing/UseCasesPage";
import dynamic from "next/dynamic";
import type { Tool } from "@/data/tools";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import type { MarketingPlan } from "./pages/EffectMarketingPricingPage";
import type { ThanksToolMetadata } from "./pages/EffectMarketingThanksPage";

const EffectMarketingBlogPage = dynamic(
  () =>
    import("./pages/EffectMarketingBlogPage").then(
      (module) => module.EffectMarketingBlogPage,
    ),
  { ssr: false, loading: () => null },
);

/** Loads each Effect UI chunk only when the ?effect=1 branch renders. */
const EffectMarketingComparePage = dynamic(
  () =>
    import("./pages/EffectMarketingComparePage").then(
      (module) => module.EffectMarketingComparePage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingAlternativesPage = dynamic(
  () =>
    import("./pages/EffectMarketingAlternativesPage").then(
      (module) => module.EffectMarketingAlternativesPage,
    ),
  { ssr: false, loading: () => null },
);

/** Loads each Effect UI detail chunk only when its `?effect=1` branch renders. */
const EffectMarketingBlogDetailPage = dynamic(
  () =>
    import("./pages/EffectMarketingBlogDetailPage").then(
      (module) => module.EffectMarketingBlogDetailPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingMarketplaceDetailPage = dynamic(
  () =>
    import("./pages/EffectMarketingMarketplaceDetailPage").then(
      (module) => module.EffectMarketingMarketplaceDetailPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingCompareDetailPage = dynamic(
  () =>
    import("./pages/EffectMarketingCompareDetailPage").then(
      (module) => module.EffectMarketingCompareDetailPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingAlternativeDetailPage = dynamic(
  () =>
    import("./pages/EffectMarketingAlternativeDetailPage").then(
      (module) => module.EffectMarketingAlternativeDetailPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingUseCaseDetailPage = dynamic(
  () =>
    import("./pages/EffectMarketingUseCaseDetailPage").then(
      (module) => module.EffectMarketingUseCaseDetailPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingPersonaDetailPage = dynamic(
  () =>
    import("./pages/EffectMarketingPersonaDetailPage").then(
      (module) => module.EffectMarketingPersonaDetailPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingUseCasesPage = dynamic(
  () =>
    import("./pages/EffectMarketingUseCasesPage").then(
      (module) => module.EffectMarketingUseCasesPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingPersonasPage = dynamic(
  () =>
    import("./pages/EffectMarketingPersonasPage").then(
      (module) => module.EffectMarketingPersonasPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingHomePage = dynamic(
  () =>
    import("./pages/EffectMarketingHomePage").then(
      (module) => module.EffectMarketingHomePage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingFeaturesPage = dynamic(
  () =>
    import("./pages/EffectMarketingFeaturesPage").then(
      (module) => module.EffectMarketingFeaturesPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingFeatureDetailPage = dynamic(
  () =>
    import("./pages/EffectMarketingFeatureDetailPage").then(
      (module) => module.EffectMarketingFeatureDetailPage,
    ),
  { ssr: false, loading: () => null },
);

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

const EffectMarketingMarketplacePage = dynamic(
  () =>
    import("./pages/EffectMarketingMarketplacePage").then(
      (module) => module.EffectMarketingMarketplacePage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingLearnPage = dynamic(
  () =>
    import("./pages/EffectMarketingLearnPage").then(
      (module) => module.EffectMarketingLearnPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingLearnCategoryPage = dynamic(
  () =>
    import("./pages/EffectMarketingLearnCategoryPage").then(
      (module) => module.EffectMarketingLearnCategoryPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingLearnDetailPage = dynamic(
  () =>
    import("./pages/EffectMarketingLearnDetailPage").then(
      (module) => module.EffectMarketingLearnDetailPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingAutomatePage = dynamic(
  () =>
    import("./pages/EffectMarketingAutomatePage").then(
      (module) => module.EffectMarketingAutomatePage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingAutomateDetailPage = dynamic(
  () =>
    import("./pages/EffectMarketingAutomateDetailPage").then(
      (module) => module.EffectMarketingAutomateDetailPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingAutomateAppPage = dynamic(
  () =>
    import("./pages/EffectMarketingAutomateAppPage").then(
      (module) => module.EffectMarketingAutomateAppPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingGuideLandingPage = dynamic(
  () =>
    import("./pages/EffectMarketingGuideLandingPage").then(
      (module) => module.EffectMarketingGuideLandingPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingBestAssistantHubPage = dynamic(
  () =>
    import("./pages/EffectMarketingBestAssistantHubPage").then(
      (module) => module.EffectMarketingBestAssistantHubPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingChiefOfStaffPage = dynamic(
  () =>
    import("./pages/EffectMarketingChiefOfStaffPage").then(
      (module) => module.EffectMarketingChiefOfStaffPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingInboxZeroPage = dynamic(
  () =>
    import("./pages/EffectMarketingInboxZeroPage").then(
      (module) => module.EffectMarketingInboxZeroPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingOpenSourcePage = dynamic(
  () =>
    import("./pages/EffectMarketingOpenSourcePage").then(
      (module) => module.EffectMarketingOpenSourcePage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingBrandPage = dynamic(
  () =>
    import("./pages/EffectMarketingBrandPage").then(
      (module) => module.EffectMarketingBrandPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingDownloadPage = dynamic(
  () =>
    import("./pages/EffectMarketingDownloadPage").then(
      (module) => module.EffectMarketingDownloadPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingCliPage = dynamic(
  () =>
    import("./pages/EffectMarketingCliPage").then(
      (module) => module.EffectMarketingCliPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingBotsPage = dynamic(
  () =>
    import("./pages/EffectMarketingBotsPage").then(
      (module) => module.EffectMarketingBotsPage,
    ),
  { ssr: false, loading: () => null },
);

const EffectMarketingPaymentSuccessPage = dynamic(
  () =>
    import("./pages/EffectMarketingPaymentSuccessPage").then(
      (module) => module.EffectMarketingPaymentSuccessPage,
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
 * The hub's cards and pagination are the ported page; FinalSection is shared
 * landing chrome that keeps its React scroll animation and image output.
 */
export function EffectMarketingCompareBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: ComparePageProps;
}) {
  return (
    <>
      <EffectMarketingComparePage apiBaseUrl={apiBaseUrl} content={content} />
      <FinalSection />
    </>
  );
}

export function EffectMarketingAlternativesBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: AlternativesPageProps;
}) {
  return (
    <>
      <EffectMarketingAlternativesPage
        apiBaseUrl={apiBaseUrl}
        content={content}
      />
      <FinalSection />
    </>
  );
}

/**
 * The detail article is the ported page; FinalSection is shared landing chrome
 * that keeps its React scroll animation and image output. The route's
 * `notFound()` runs before this branch, so a missing slug never reaches it.
 */
export function EffectMarketingCompareDetailBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: CompareDetailProps;
}) {
  return (
    <>
      <EffectMarketingCompareDetailPage
        apiBaseUrl={apiBaseUrl}
        content={content}
      />
      <FinalSection />
    </>
  );
}

export function EffectMarketingAlternativeDetailBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: AlternativeDetailProps;
}) {
  return (
    <>
      <EffectMarketingAlternativeDetailPage
        apiBaseUrl={apiBaseUrl}
        content={content}
      />
      <FinalSection />
    </>
  );
}

/**
 * The use-case detail is the ported page inside the React client's own
 * `<div className="relative">`; FinalSection stays React below it. The route's
 * `notFound()` runs before this branch, so a missing slug never reaches it.
 */
export function EffectMarketingUseCaseDetailBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: UseCaseDetailProps;
}) {
  return (
    <div className="relative">
      <EffectMarketingUseCaseDetailPage
        apiBaseUrl={apiBaseUrl}
        content={content}
      />
      <FinalSection />
    </div>
  );
}

/**
 * The persona article is the ported page; FinalSection is shared landing
 * chrome that stays React below it. Featured personas keep their bespoke React
 * client and never reach this branch.
 */
export function EffectMarketingPersonaDetailBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: PersonaDetailProps;
}) {
  return (
    <>
      <EffectMarketingPersonaDetailPage
        apiBaseUrl={apiBaseUrl}
        content={content}
      />
      <FinalSection />
    </>
  );
}

/**
 * Explore, community and the publish CTA are the ported page; the route keeps
 * the page's own `<div>` wrapper and FinalSection stays React below it.
 */
export function EffectMarketingUseCasesBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: UseCasesPageProps;
}) {
  return (
    <>
      <EffectMarketingUseCasesPage apiBaseUrl={apiBaseUrl} content={content} />
      <FinalSection />
    </>
  );
}

export function EffectMarketingPersonasBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: PersonasPageProps;
}) {
  return (
    <>
      <EffectMarketingPersonasPage apiBaseUrl={apiBaseUrl} content={content} />
      <FinalSection />
    </>
  );
}

/**
 * The blog index is the ported page; the landing shell, its nav and footer
 * stay React. The route loads and maps the same posts `BlogList` receives,
 * image dimensions included, so both branches render identical cards.
 */
export function EffectMarketingBlogBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: BlogProps;
}) {
  return <EffectMarketingBlogPage apiBaseUrl={apiBaseUrl} content={content} />;
}

/**
 * The article is the ported page; FinalSection is shared landing chrome that
 * keeps its React scroll animation and image output. The route's `notFound()`
 * runs before this branch, so a missing slug never reaches it.
 */
export function EffectMarketingBlogDetailBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: BlogDetailProps;
}) {
  return (
    <>
      <EffectMarketingBlogDetailPage
        apiBaseUrl={apiBaseUrl}
        content={content}
      />
      <FinalSection />
    </>
  );
}

/**
 * The integration detail is the ported page; the route keeps the page's own
 * `relative` wrapper, so the DOM matches the React branch selector for
 * selector. The bearer-token modal stays React and needs a connect flow, so
 * this branch renders the resting buttons only.
 */
export function EffectMarketingMarketplaceDetailBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: MarketplaceDetailProps;
}) {
  return (
    <EffectMarketingMarketplaceDetailPage
      apiBaseUrl={apiBaseUrl}
      content={content}
    />
  );
}

/**
 * The landing content is the ported page; the branch keeps React's own
 * `relative overflow-hidden` page box and FinalSection below it. The route
 * resolves the release pill, plan catalogue, explore workflows and the
 * contributors strip, so both branches read one snapshot.
 */
export function EffectMarketingHomeBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: HomeProps;
}) {
  return (
    <div className="relative overflow-hidden">
      <EffectMarketingHomePage apiBaseUrl={apiBaseUrl} content={content} />
      <FinalSection showSocials={false} />
    </div>
  );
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
      <EffectMarketingFeaturesPage apiBaseUrl={apiBaseUrl} content={content} />
      <FinalSection />
    </>
  );
}

/**
 * The feature article is the ported page, inside the same
 * `w-full min-h-screen` box the React client owns, so `FinalSection` stays
 * React below it. The route only takes this branch for a slug whose demo is
 * ported, and runs `notFound()` before it, so a missing slug never arrives.
 */
export function EffectMarketingFeatureDetailBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: FeatureDetailProps;
}) {
  return (
    <div className="w-full min-h-screen">
      <EffectMarketingFeatureDetailPage
        apiBaseUrl={apiBaseUrl}
        content={content}
      />
      <FinalSection />
    </div>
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
 * The marketplace's header, filters, card grid and A-to-Z directory are the
 * ported page; the route keeps the page's own two wrapper boxes and
 * FinalSection stays React below them, so the route's DOM and the parity
 * harness's selector match both branches.
 */
export function EffectMarketingMarketplaceBranch({
  apiBaseUrl,
  native,
  directory,
  directoryTotalPages,
  initialSearch,
  initialCategory,
}: {
  apiBaseUrl: string;
  native: MarketplaceProps["native"];
  directory: MarketplaceProps["directory"];
  directoryTotalPages: number;
  initialSearch: string;
  initialCategory: string;
}) {
  return (
    <div className="min-h-screen pt-16 pb-16">
      <div className="relative z-1 mx-auto mt-10 max-w-7xl px-6">
        <EffectMarketingMarketplacePage
          apiBaseUrl={apiBaseUrl}
          native={native}
          directory={directory}
          directoryTotalPages={directoryTotalPages}
          initialSearch={initialSearch}
          initialCategory={initialCategory}
        />
      </div>
      <FinalSection />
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

/**
 * The six `/ai-assistant-*` and `/how-to-use-*` guides share one template and
 * one data file per slug: the route loads the guide and both branches render
 * it. `FinalSection` is shared landing chrome that stays React below it.
 */
export function EffectMarketingGuideLandingBranch({
  apiBaseUrl,
  guide,
}: {
  apiBaseUrl: string;
  guide: GuideData;
}) {
  return (
    <>
      <EffectMarketingGuideLandingPage apiBaseUrl={apiBaseUrl} guide={guide} />
      <FinalSection />
    </>
  );
}

/**
 * The four `/best-ai-*` buyer's guides share one template: the route resolves
 * the ranked comparisons and guide links, and both branches render them.
 * `FinalSection` is shared landing chrome that stays React below the article.
 */
export function EffectMarketingBestAssistantHubBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: BestAssistantHubProps;
}) {
  return (
    <>
      <EffectMarketingBestAssistantHubPage
        apiBaseUrl={apiBaseUrl}
        content={content}
      />
      <FinalSection />
    </>
  );
}

/**
 * The chief-of-staff page keeps the React client's own `<div className="w-full">`
 * wrapper: the Effect page renders the hero and every section as its children,
 * and FinalSection stays React below them, so the route's DOM and the parity
 * harness's selector match both branches.
 */
export function EffectMarketingChiefOfStaffBranch({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  return (
    <div className="w-full">
      <EffectMarketingChiefOfStaffPage apiBaseUrl={apiBaseUrl} />
      <FinalSection />
    </div>
  );
}

/** Same wrapper contract as the chief-of-staff page. */
export function EffectMarketingInboxZeroBranch({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  return (
    <div className="w-full">
      <EffectMarketingInboxZeroPage apiBaseUrl={apiBaseUrl} />
      <FinalSection />
    </div>
  );
}

/**
 * The route keeps the client's own page `<header>` above this branch, so the
 * port starts at the first section. FinalSection stays React below it, inside
 * the same `w-full` wrapper the React client owns.
 */
export function EffectMarketingOpenSourceBranch({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  return (
    <div className="w-full">
      <EffectMarketingOpenSourcePage apiBaseUrl={apiBaseUrl} />
      <FinalSection />
    </div>
  );
}

// ---------------------------------------------------------------------------
// /brand, /download, /cli, /bots and /payment/success
// ---------------------------------------------------------------------------

/**
 * The whole asset page is the ported one: its root box is the React page's own
 * wrapper, so the route renders the branch instead of that wrapper and the
 * parity harness's selector matches both branches.
 */
export function EffectMarketingBrandBranch({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  return <EffectMarketingBrandPage apiBaseUrl={apiBaseUrl} />;
}

/**
 * The hero and the three download sections are the ported page; the page
 * detects the platform and queries the release itself, as the React client
 * does, so the route hands over nothing but the API base URL.
 */
export function EffectMarketingDownloadBranch({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  return <EffectMarketingDownloadPage apiBaseUrl={apiBaseUrl} />;
}

/**
 * The hero, the three steps and the FAQ are the ported page. The route hands
 * over the same install commands and self-host copy the React client imports,
 * so both branches read one source of truth.
 */
export function EffectMarketingCliBranch({
  apiBaseUrl,
  installCommands,
  faqs,
  requirements,
  selfHostDocsUrl,
  cliReferenceUrl,
  repoUrl,
}: {
  apiBaseUrl: string;
  installCommands: { npm: string; pnpm: string; bun: string };
  faqs: readonly { question: string; answer: string }[];
  requirements: readonly { label: string; detail: string }[];
  selfHostDocsUrl: string;
  cliReferenceUrl: string;
  repoUrl: string;
}) {
  return (
    <EffectMarketingCliPage
      apiBaseUrl={apiBaseUrl}
      installCommands={installCommands}
      faqs={faqs}
      requirements={requirements}
      selfHostDocsUrl={selfHostDocsUrl}
      cliReferenceUrl={cliReferenceUrl}
      repoUrl={repoUrl}
    />
  );
}

/**
 * The hero, the cards and the guide are the ported page. The route resolves the
 * cards `useBotCards()` would produce for this deployment and hands them over,
 * so the hosted branch paints GAIA Cloud's five bots exactly as React does.
 */
export function EffectMarketingBotsBranch({
  apiBaseUrl,
  bots,
  commandGroups,
  faqs,
  hosted,
}: {
  apiBaseUrl: string;
  bots: readonly {
    id: string;
    icon: string;
    name: string;
    description: string;
    reach: string;
    primaryAction?: { label: string; href: string; external?: boolean };
    secondaryAction?: { label: string; href: string; external?: boolean };
    setupCommand?: string;
  }[];
  commandGroups: readonly {
    commands: readonly string[];
    description: string;
  }[];
  faqs: readonly { question: string; answer: string }[];
  hosted: boolean;
}) {
  return (
    <EffectMarketingBotsPage
      apiBaseUrl={apiBaseUrl}
      bots={bots}
      commandGroups={commandGroups}
      faqs={faqs}
      hosted={hosted}
    />
  );
}

/**
 * The verifying, success and error frames are the ported page; the route keeps
 * Dodo's `?subscription_id=` and hands it over, the same value the React page
 * reads. Verification runs inside the port, on the same retry schedule.
 */
export function EffectMarketingPaymentSuccessBranch({
  apiBaseUrl,
  subscriptionId,
}: {
  apiBaseUrl: string;
  subscriptionId: string | null;
}) {
  return (
    <EffectMarketingPaymentSuccessPage
      apiBaseUrl={apiBaseUrl}
      subscriptionId={subscriptionId}
    />
  );
}

// ---------------------------------------------------------------------------
// /learn and /automate
// ---------------------------------------------------------------------------

/**
 * The glossary hub's headings, category groups and pager are the ported page;
 * the route keeps its `JsonLd` and the landing shell, and FinalSection stays
 * React below the content.
 */
export function EffectMarketingLearnBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: LearnProps;
}) {
  return (
    <>
      <EffectMarketingLearnPage apiBaseUrl={apiBaseUrl} content={content} />
      <FinalSection />
    </>
  );
}

/** Same contract as the hub: `CategoryHubPage`'s content is the ported page. */
export function EffectMarketingLearnCategoryBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: LearnCategoryProps;
}) {
  return (
    <>
      <EffectMarketingLearnCategoryPage
        apiBaseUrl={apiBaseUrl}
        content={content}
      />
      <FinalSection />
    </>
  );
}

/**
 * The definition, its sections, FAQ and cross-links are the ported page. The
 * route's `notFound()` runs before this branch, so a missing term never
 * reaches it.
 */
export function EffectMarketingLearnDetailBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: LearnDetailProps;
}) {
  return (
    <>
      <EffectMarketingLearnDetailPage
        apiBaseUrl={apiBaseUrl}
        content={content}
      />
      <FinalSection />
    </>
  );
}

/**
 * The automate hub's letter nav, grouped cards, pager and CTA are the ported
 * page; FinalSection is shared landing chrome that stays React below them.
 */
export function EffectMarketingAutomateBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: AutomateProps;
}) {
  return (
    <>
      <EffectMarketingAutomatePage apiBaseUrl={apiBaseUrl} content={content} />
      <FinalSection />
    </>
  );
}

/**
 * The combo article is the ported page. The route's `notFound()` runs before
 * this branch, so a missing combo never reaches it.
 */
export function EffectMarketingAutomateDetailBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: AutomateDetailProps;
}) {
  return (
    <>
      <EffectMarketingAutomateDetailPage
        apiBaseUrl={apiBaseUrl}
        content={content}
      />
      <FinalSection />
    </>
  );
}

/**
 * `/automate/with/[app]` keeps the React page's own header and grid; the route
 * resolves the app and its combos before this branch.
 */
export function EffectMarketingAutomateAppBranch({
  apiBaseUrl,
  content,
}: {
  apiBaseUrl: string;
  content: AutomateAppProps;
}) {
  return (
    <>
      <EffectMarketingAutomateAppPage
        apiBaseUrl={apiBaseUrl}
        content={content}
      />
      <FinalSection />
    </>
  );
}
