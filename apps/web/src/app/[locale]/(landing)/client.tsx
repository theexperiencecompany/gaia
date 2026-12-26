"use client";

import dynamic from "next/dynamic";
import { useEffect } from "react";
import { HydrateOnVisible } from "@/components/shared/HydrateOnVisible";
import { DealtSkins } from "@/features/landing/components/home/gaias/DealtSkins";
import type { Skin } from "@/features/landing/components/home/gaias/skins";
import { HomeHero } from "@/features/landing/components/home/HomeHero";
import LazyMotionProvider from "@/features/landing/components/LazyMotionProvider";
import { homepageFAQs } from "@/lib/faq";

// Below the fold: split out of the first bundle.
const Traits = dynamic(() =>
  import("@/features/landing/components/home/traits/Traits").then((m) => ({
    default: m.Traits,
  })),
);
const YourData = dynamic(() =>
  import("@/features/landing/components/home/trust/YourData").then((m) => ({
    default: m.YourData,
  })),
);
const AppsCloud = dynamic(() =>
  import("@/features/landing/components/home/apps/AppsCloud").then((m) => ({
    default: m.AppsCloud,
  })),
);
const TakeWithYou = dynamic(() =>
  import("@/features/landing/components/home/TakeWithYou").then((m) => ({
    default: m.TakeWithYou,
  })),
);
const HomeClosing = dynamic(() =>
  import("@/features/landing/components/home/HomeClosing").then((m) => ({
    default: m.HomeClosing,
  })),
);
const PricingSection = dynamic(
  () => import("@/features/landing/components/sections/PricingSection"),
);
const FAQAccordion = dynamic(() =>
  import("@/features/pricing/components/FAQAccordion").then((m) => ({
    default: m.FAQAccordion,
  })),
);

export default function LandingPageClient({
  skins,
}: Readonly<{ skins: readonly Skin[] }>) {
  useEffect(() => {
    document.documentElement.style.overflowY = "scroll";

    return () => {
      document.documentElement.style.overflowY = "auto";
    };
  }, []);

  return (
    <DealtSkins skins={skins}>
      <LazyMotionProvider>
        {/* The one place that sets the space between sections; none brings its own. */}
        <div className="flex flex-col gap-28 sm:gap-40">
          <HomeHero />
          <HydrateOnVisible>
            <Traits />
          </HydrateOnVisible>
          <HydrateOnVisible>
            <AppsCloud />
          </HydrateOnVisible>
          <HydrateOnVisible>
            <TakeWithYou />
          </HydrateOnVisible>
          <HydrateOnVisible>
            <YourData />
          </HydrateOnVisible>
          {/* Conversion section: hydrated (and its prices fetched) at page load, never deferred. */}
          <PricingSection />
          <HydrateOnVisible>
            {/* Pulled up by the padding under its last question, which would read as a wider gap. */}
            <div className="mx-auto -mb-5 max-w-6xl px-5">
              <FAQAccordion faqs={homepageFAQs} />
            </div>
          </HydrateOnVisible>
          <HydrateOnVisible>
            <HomeClosing />
          </HydrateOnVisible>
        </div>
      </LazyMotionProvider>
    </DealtSkins>
  );
}
