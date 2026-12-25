"use client";

import { LinkButton } from "@/components/shared/LinkButton";
import { signupCtaHref } from "@/features/auth/utils/signupCta";
import { PhoneStage } from "@/features/landing/components/home/chat/PhoneStage";
import {
  Scatter,
  type Scattered,
} from "@/features/landing/components/home/gaias/Scatter";
import { Mascot } from "@/features/mascot/components/Mascot";
import { DEFAULT_MASCOT } from "@/features/mascot/config/mascot";
import { track } from "@/lib/analytics";

const icon = (name: string) => `/images/icons/macos/${name}.webp`;

const AROUND: readonly Scattered[] = [
  { x: -572, y: 188, size: 88, tilt: -8 },
  { icon: icon("mail"), x: -458, y: 308, size: 62, tilt: 8 },
  { x: -590, y: 418, size: 68, tilt: 8 },
  { icon: icon("notion"), x: -470, y: 534, size: 58, tilt: -7 },
  { icon: icon("calendar"), x: 462, y: 196, size: 62, tilt: -8 },
  { x: 580, y: 302, size: 92, tilt: 8 },
  { icon: icon("slack"), x: 464, y: 418, size: 60, tilt: 7 },
  { x: 584, y: 532, size: 74, tilt: -7 },
];

/** What you get, how, and GAIA doing it. */
export function HomeHero() {
  return (
    <section className="relative overflow-x-clip px-3 pt-26 sm:px-5 sm:pt-28">
      <Scatter items={AROUND} firstSkin={0} />
      <div className="relative mx-auto flex max-w-4xl flex-col items-center text-center">
        <Mascot
          look={DEFAULT_MASCOT}
          size={148}
          isAlive
          pokeLabel="Say hi to GAIA"
        />
        <h1 className="mt-6 text-balance font-serif text-5xl leading-[1.02] font-semibold tracking-[-0.025em] text-ink-strong sm:text-6xl lg:text-7xl">
          Get a workday back every week
        </h1>
        <p className="mt-5 max-w-xl text-pretty text-lg leading-relaxed text-ink-muted sm:text-xl">
          Text GAIA the busywork. It does the whole job, and only asks when it
          matters.
        </p>
        <div className="mt-7 flex gap-2.5">
          <LinkButton
            href={signupCtaHref()}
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
      <div className="mt-32 sm:mt-40">
        <PhoneStage />
      </div>
    </section>
  );
}
