"use client";

import { LinkButton } from "@/components/shared/LinkButton";
import { SIGNUP_PATH } from "@/features/auth/constants";
import { PhoneStage } from "@/features/landing/components/home/chat/PhoneStage";
import { HeroScene } from "@/features/landing/components/home/gaias/HeroScene";
import { HomeGaia } from "@/features/landing/components/home/HomeGaia";
import { track } from "@/lib/analytics";

/** What you get, how, and GAIA doing it. */
export function HomeHero() {
  return (
    <section className="relative overflow-x-clip px-3 pt-34 sm:px-5 sm:pt-40">
      <div className="relative mx-auto flex max-w-4xl flex-col items-center text-center">
        <HomeGaia size={148} isFirst />
        <h1 className="mt-4 text-balance font-serif text-4xl leading-none min-[23.5rem]:mt-6 min-[23.5rem]:text-5xl font-semibold tracking-tight text-ink-strong sm:text-6xl lg:text-7xl">
          Get a workday back every week
        </h1>
        <p className="mt-3 max-w-xl text-pretty text-base leading-relaxed text-ink-muted min-[23.5rem]:mt-5 min-[23.5rem]:text-lg sm:text-xl">
          Text GAIA the busywork. It does the whole job, and only asks when it
          matters.
        </p>
        <div className="mt-5 flex gap-2.5 min-[23.5rem]:mt-7">
          <LinkButton
            href={SIGNUP_PATH}
            size="lg"
            onClick={() =>
              track("cta:get_started_clicked", { has_small_text: false })
            }
          >
            Get started
          </LinkButton>
          <LinkButton href="/bots" size="lg" variant="default-soft">
            Text GAIA
          </LinkButton>
        </div>
      </div>
      {/* After the buttons, so the keyboard reaches those first. */}
      <HeroScene />
      <div className="mt-32 sm:mt-40">
        <PhoneStage />
      </div>
    </section>
  );
}
