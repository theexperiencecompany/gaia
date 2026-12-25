"use client";

import { ArrowRight02Icon } from "@icons";
import { DEFAULT_MASCOT } from "@shared/mascot/options";
import type { MascotActivity } from "@shared/mascot/state";
import * as m from "motion/react-m";
import Image from "next/image";
import { useMemo, useRef, useState } from "react";
import { Press } from "@/components/card-kit/press";
import { SiteLink } from "@/components/seo/SiteLink";
import {
  APP_SPOTS,
  type AppSpot,
} from "@/features/landing/components/home/apps/apps";
import { OwnComputer } from "@/features/landing/components/home/apps/OwnComputer";
import { AppTile } from "@/features/landing/components/home/gaias/AppTile";
import { HomeHeading } from "@/features/landing/components/home/HomeHeading";
import { Mascot } from "@/features/mascot/components/Mascot";
import { cn } from "@/lib/utils";

const RESTING: MascotActivity = { state: "idle" };
const FLIGHT_MS = 900;
/** When in its flight an app reaches GAIA. */
const ARRIVES = 0.5;

/** Off to GAIA and gone, then back in its own place. */
const flight = (x: number, y: number): Keyframe[] => [
  { transform: "none", opacity: 1, easing: "cubic-bezier(0.5, 0, 0.75, 0)" },
  {
    transform: `translate(${x}px, ${y}px) scale(0.45)`,
    opacity: 1,
    offset: ARRIVES,
  },
  {
    transform: `translate(${x}px, ${y}px) scale(0.3)`,
    opacity: 0,
    offset: 0.54,
  },
  { transform: "scale(0.5)", opacity: 0, offset: 0.6, easing: "ease-out" },
  { transform: "none", opacity: 1 },
];

/** The apps GAIA works in, floating around it; click one and it flies into GAIA's hands. */
export function AppsCloud() {
  const middleRef = useRef<HTMLDivElement>(null);
  const [held, setHeld] = useState<AppSpot | null>(null);
  const activity = useMemo<MascotActivity>(
    () => (held ? { state: "idle", app: held.src } : RESTING),
    [held],
  );

  const give = (app: AppSpot, icon: HTMLElement) => {
    const middle = middleRef.current?.getBoundingClientRect();
    const isCalm = window.matchMedia("(prefers-reduced-motion: reduce)");
    if (!middle || isCalm.matches) {
      setHeld(app);
      return;
    }
    const from = icon.getBoundingClientRect();
    icon.animate(
      flight(
        middle.left + middle.width / 2 - from.left - from.width / 2,
        middle.top + middle.height * 0.8 - from.top - from.height / 2,
      ),
      { duration: FLIGHT_MS },
    );
    setTimeout(() => setHeld(app), FLIGHT_MS * ARRIVES);
  };

  return (
    <section className="overflow-x-clip">
      <HomeHeading title="If you can use it, so can GAIA" />
      <p
        aria-live="polite"
        className="mx-auto mt-4 h-14 max-w-xl px-5 text-center text-lg text-ink-muted"
      >
        {held ? (
          <>
            In <span className="font-medium text-ink-strong">{held.name}</span>,
            GAIA {held.does}.
          </>
        ) : (
          "Hand it one and see what it does there."
        )}
      </p>
      <div className="@container-size relative mx-auto mt-2 h-110 max-w-5xl max-sm:h-100">
        <div
          ref={middleRef}
          className="absolute top-1/2 left-1/2 -translate-1/2"
        >
          <Mascot
            look={DEFAULT_MASCOT}
            size={160}
            isAlive
            activity={activity}
            pokeLabel="Say hi to GAIA"
          />
        </div>
        {APP_SPOTS.map((app, index) => {
          const { name, src, isLogo, x, y, size, tilt, isFar } = app;
          return (
            <m.div
              key={name}
              className={cn(
                "absolute -translate-1/2",
                isFar && "max-sm:hidden",
              )}
              // They come out of GAIA once, the first time they are seen.
              style={{ left: `${x}%`, top: `${y}%` }}
              initial={{
                x: `${50 - x}cqw`,
                y: `${50 - y}cqh`,
                scale: 0.3,
                opacity: 0,
              }}
              whileInView={{
                x: "0cqw",
                y: "0cqh",
                scale: 1,
                opacity: isFar ? 0.75 : 1,
              }}
              viewport={{ once: true, amount: 0.2 }}
              transition={{
                type: "spring",
                stiffness: 90,
                damping: 16,
                delay: index * 0.03,
              }}
            >
              <div
                className="animate-[home-float_6s_ease-in-out_infinite_alternate] motion-reduce:animate-none"
                style={{ animationDelay: `${index * -1.3}s` }}
              >
                <Press
                  aria-label={`Give GAIA ${name}`}
                  aria-pressed={held === app}
                  onPress={(event) => give(app, event.currentTarget)}
                  // The padding is room to miss by.
                  className="block cursor-pointer rounded-2xl p-2 outline-accent transition-[scale] duration-200 ease-out hover:scale-112 active:scale-95"
                >
                  <span className="block" style={{ rotate: `${tilt}deg` }}>
                    {isLogo ? (
                      <AppTile src={src} size={Math.round(size * 0.84)} />
                    ) : (
                      <Image
                        src={src}
                        alt=""
                        width={size * 2}
                        height={size * 2}
                        draggable={false}
                        style={{ width: size, height: size }}
                      />
                    )}
                  </span>
                </Press>
              </div>
            </m.div>
          );
        })}
      </div>
      <SiteLink
        href="/marketplace"
        className="group mx-auto mt-4 flex w-max items-center gap-1.5 text-ink-muted transition-colors hover:text-ink"
      >
        See everything it connects to
        <ArrowRight02Icon className="size-4.5 transition-transform group-hover:translate-x-0.5" />
      </SiteLink>
      <div className="mx-auto mt-16 max-w-6xl px-3 sm:px-5">
        <OwnComputer />
      </div>
    </section>
  );
}
