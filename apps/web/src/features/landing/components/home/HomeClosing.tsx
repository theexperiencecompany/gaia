"use client";

import { LinkButton } from "@/components/shared/LinkButton";
import { signupCtaHref } from "@/features/auth/utils/signupCta";
import { GaiaOrb } from "@/features/landing/components/home/gaias/GaiaOrb";
import {
  Scatter,
  type Scattered,
} from "@/features/landing/components/home/gaias/Scatter";
import { HomeHeading } from "@/features/landing/components/home/HomeHeading";
import { ProDailyPriceHeading } from "@/features/pricing/components/ProDailyPriceHeading";
import { track } from "@/lib/analytics";

/** An even ring around the words: the same gap between every two, at sizes and heights that never line up. */
const FRIENDS: readonly Scattered[] = [
  { x: -12, y: 50, size: 100, tilt: 6 },
  { x: 276, y: 74, size: 54, tilt: -9 },
  { x: 500, y: 146, size: 84, tilt: 8 },
  { x: 412, y: 330, size: 106, tilt: -7 },
  { x: 128, y: 366, size: 56, tilt: 10 },
  { x: -142, y: 344, size: 86, tilt: -6 },
  { x: -392, y: 330, size: 52, tilt: 9 },
  { x: -520, y: 178, size: 96, tilt: -9 },
  { x: -298, y: 70, size: 60, tilt: 7 },
];
/** After the ones beside the headline at the top of the page. */
const FIRST_SKIN = 8;

/** The last word, with other people's GAIAs around it. */
export function HomeClosing() {
  return (
    <section className="relative flex flex-col items-center overflow-x-clip xl:h-108 xl:pt-41">
      <Scatter items={FRIENDS} firstSkin={FIRST_SKIN} />
      <div className="relative flex flex-col items-center">
        <HomeHeading
          title={
            <ProDailyPriceHeading afterPrice="a day to never do busywork again" />
          }
        />
        <LinkButton
          href={signupCtaHref()}
          size="lg"
          className="mt-8"
          onClick={() =>
            track("cta:get_started_clicked", { has_small_text: false })
          }
        >
          Get started
        </LinkButton>
      </div>
      <div className="mt-14 flex items-end gap-10 xl:hidden">
        <GaiaOrb turn={FIRST_SKIN} size={64} />
        <GaiaOrb turn={FIRST_SKIN + 1} size={88} />
        <GaiaOrb turn={FIRST_SKIN + 2} size={64} />
      </div>
    </section>
  );
}
