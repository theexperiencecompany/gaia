"use client";

import { useMemo, useState } from "react";
import { LinkButton } from "@/components/shared/LinkButton";
import { HomeHeading } from "@/features/landing/components/home/HomeHeading";
import { Mascot } from "@/features/mascot/components/Mascot";
import { DEFAULT_MASCOT } from "@/features/mascot/config/mascot";
import type { MascotActivity } from "@/features/mascot/utils/mascotState";
import { siteConfig } from "@/lib/seo";

const LOCK = "/images/landing/lock.webp";
/** The lock's width on a ball of 400. */
const LOCK_SIZE = 190;

/** Why it can be trusted with a whole life: GAIA holds the lock, and anyone can check. */
export function YourData() {
  const [isLookingAway, setIsLookingAway] = useState(false);
  const activity = useMemo<MascotActivity>(
    () => ({
      state: "idle",
      paper: {
        src: LOCK,
        size: LOCK_SIZE,
        mood: isLookingAway ? "shut" : "delighted",
      },
    }),
    [isLookingAway],
  );

  return (
    <section className="flex flex-col items-center">
      <Mascot
        look={DEFAULT_MASCOT}
        size={176}
        isAlive
        activity={activity}
        pokeLabel="Ask GAIA to look away"
        onPoke={() => setIsLookingAway(!isLookingAway)}
      />
      <div className="mt-16">
        <HomeHeading title="Your data stays yours">
          Never sold. Never used to train a model.
        </HomeHeading>
      </div>
      <div className="mt-8 flex gap-2">
        <LinkButton
          href={siteConfig.links.repo}
          target="_blank"
          rel="noopener noreferrer"
          size="lg"
          variant="default-soft"
        >
          Read the code
        </LinkButton>
        <LinkButton href="/open-source-ai-assistant" size="lg" variant="ghost">
          Run it yourself
        </LinkButton>
      </div>
    </section>
  );
}
