"use client";

import { LinkButton } from "@/components/shared/LinkButton";
import { SIGNUP_PATH } from "@/features/auth/constants";
import {
  type Friend,
  FriendGaia,
} from "@/features/landing/components/home/gaias/FriendGaia";
import {
  Scatter,
  type Scattered,
} from "@/features/landing/components/home/gaias/Scatter";
import { HomeHeading } from "@/features/landing/components/home/HomeHeading";
import { ProDailyPriceHeading } from "@/features/pricing/components/ProDailyPriceHeading";
import { track } from "@/lib/analytics";

/** An even ring around the words: the same gap between every two, at sizes and heights that never line up. */
const FRIENDS: readonly Scattered[] = [
  { friend: "violet", x: -12, y: 50, size: 100, tilt: 6 },
  { friend: "mint", x: 276, y: 74, size: 54, tilt: -9 },
  { friend: "coral", x: 500, y: 146, size: 84, tilt: 8 },
  { friend: "sunshine", x: 412, y: 330, size: 106, tilt: -7 },
  { friend: "bubblegum", x: 128, y: 366, size: 56, tilt: 10 },
  { friend: "sky", x: -142, y: 344, size: 86, tilt: -6 },
  { friend: "lime", x: -392, y: 330, size: 52, tilt: 9 },
  { friend: "cherry", x: -520, y: 178, size: 96, tilt: -9 },
  { friend: "lavender", x: -298, y: 70, size: 60, tilt: 7 },
];
/** The same friends in a loose row, for a page with no margins; a phone has room for five. */
const ROW: readonly { friend: Friend; size: number; drop: number }[] = [
  { friend: "lavender", size: 52, drop: 22 },
  { friend: "cherry", size: 60, drop: 2 },
  { friend: "violet", size: 50, drop: 26 },
  { friend: "sunshine", size: 76, drop: 0 },
  { friend: "mint", size: 54, drop: 24 },
  { friend: "coral", size: 62, drop: 4 },
  { friend: "sky", size: 50, drop: 20 },
];

/** The last word, with other people's GAIAs around it. */
export function HomeClosing() {
  return (
    <section className="relative flex flex-col items-center overflow-x-clip xl:h-108 xl:pt-41">
      <Scatter items={FRIENDS} />
      <div className="relative flex flex-col items-center">
        <HomeHeading
          title={
            <ProDailyPriceHeading afterPrice="a day to never do busywork again" />
          }
        />
        <LinkButton
          href={SIGNUP_PATH}
          size="lg"
          className="mt-8"
          onClick={() =>
            track("cta:get_started_clicked", { has_small_text: false })
          }
        >
          Get started
        </LinkButton>
      </div>
      <div className="mt-14 flex items-start gap-3 pb-7 sm:gap-5 xl:hidden">
        {ROW.map(({ friend, size, drop }) => (
          <div
            key={friend}
            className="relative first:max-sm:hidden last:max-sm:hidden"
            style={{ top: drop }}
          >
            <FriendGaia friend={friend} size={size} />
          </div>
        ))}
      </div>
    </section>
  );
}
