"use client";

import { LinkButton } from "@/components/shared/LinkButton";
import { SIGNUP_PATH } from "@/features/auth/constants";
import { PhoneStage } from "@/features/landing/components/home/chat/PhoneStage";
import { AppRow } from "@/features/landing/components/home/gaias/AppRow";
import {
  Scatter,
  type Scattered,
} from "@/features/landing/components/home/gaias/Scatter";
import { HomeGaia } from "@/features/landing/components/home/HomeGaia";
import { track } from "@/lib/analytics";

const AROUND: readonly Scattered[] = [
  { x: -572, y: 188, size: 88, tilt: -8 },
  { app: "mail", x: -458, y: 308, size: 62, tilt: 8 },
  { x: -590, y: 418, size: 68, tilt: 8 },
  { app: "notion", x: -470, y: 534, size: 58, tilt: -7 },
  { app: "calendar", x: 462, y: 196, size: 62, tilt: -8 },
  { x: 580, y: 302, size: 92, tilt: 8 },
  { app: "slack", x: 464, y: 418, size: 60, tilt: 7 },
  { x: 584, y: 532, size: 74, tilt: -7 },
  { app: "github", x: -330, y: 196, size: 50, tilt: -10 },
  { app: "figma", x: -432, y: 132, size: 40, tilt: 9 },
  { app: "telegram", x: -576, y: 304, size: 40, tilt: 11, isFar: true },
  { app: "todoist", x: -356, y: 606, size: 46, tilt: 9 },
  { app: "imessage", x: -584, y: 566, size: 40, tilt: -12, isFar: true },
  { app: "zoom", x: -238, y: 124, size: 32, tilt: -6, isFar: true },
  { app: "whatsapp", x: 318, y: 152, size: 52, tilt: 10 },
  { app: "airtable", x: 212, y: 206, size: 32, tilt: -9, isFar: true },
  { app: "hubspot", x: 584, y: 176, size: 42, tilt: 7, isFar: true },
  { app: "trello", x: 432, y: 306, size: 36, tilt: 12, isFar: true },
  { app: "discord", x: 366, y: 584, size: 54, tilt: -9 },
  { app: "teams", x: 476, y: 634, size: 36, tilt: 8, isFar: true },
  { app: "drive", x: -704, y: 292, size: 56, tilt: -6, isOuter: true },
  {
    app: "asana",
    x: -724,
    y: 478,
    size: 40,
    tilt: 10,
    isFar: true,
    isOuter: true,
  },
  { app: "instagram", x: 712, y: 218, size: 50, tilt: 9, isOuter: true },
  { app: "clickup", x: 722, y: 430, size: 42, tilt: -8, isOuter: true },
];

/** What you get, how, and GAIA doing it. */
export function HomeHero() {
  return (
    <section className="relative overflow-x-clip px-3 pt-26 sm:px-5 sm:pt-28">
      <div className="relative mx-auto flex max-w-4xl flex-col items-center text-center">
        <HomeGaia size={148} isFirst />
        <h1 className="mt-6 text-balance font-serif text-5xl leading-none font-semibold tracking-tight text-ink-strong sm:text-6xl lg:text-7xl">
          Get a workday back every week
        </h1>
        <p className="mt-5 max-w-xl text-pretty text-lg leading-relaxed text-ink-muted sm:text-xl">
          Text GAIA the busywork. It does the whole job, and only asks when it
          matters.
        </p>
        <div className="mt-7 flex gap-2.5">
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
        <div className="mt-12 xl:hidden">
          <AppRow />
        </div>
      </div>
      {/* After the buttons, so the keyboard reaches those first. */}
      <Scatter items={AROUND} firstSkin={0} />
      <div className="mt-20 sm:mt-24 xl:mt-40">
        <PhoneStage />
      </div>
    </section>
  );
}
