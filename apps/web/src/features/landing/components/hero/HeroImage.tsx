import * as m from "motion/react-m";
import NextImage from "next/image";
import { useEffect, useRef, useState } from "react";
import ProgressiveImage from "@/components/ui/ProgressiveImage";
import type { TimeOfDay } from "@/features/landing/utils/timeOfDay";
import { WALLPAPER_IMAGE_QUALITY } from "../../../../../image-qualities.mjs";

/** One webp per time of day: the resizer re-encodes any source lossily, so a PNG layer only doubled the bytes. */
const WALLPAPERS: Record<TimeOfDay, string> = {
  morning: "/images/wallpapers/swiss_morning.webp",
  day: "/images/wallpapers/swiss.webp",
  evening: "/images/wallpapers/swiss_evening.webp",
  night: "/images/wallpapers/swiss_night.webp",
};

export default function HeroImage({
  timeOfDay,
  parallaxSpeed = 0.3,
}: Readonly<{
  timeOfDay: TimeOfDay;
  parallaxSpeed?: number;
}>) {
  const containerRef = useRef<HTMLDivElement>(null);
  const transformRef = useRef<HTMLDivElement>(null);
  const rafRef = useRef<number | null>(null);

  const [previousTime, setPreviousTime] = useState<TimeOfDay | null>(null);
  const [lastTime, setLastTime] = useState<TimeOfDay>(timeOfDay);

  // Adjust state during render (the documented pattern) so the crossfade can
  // render the outgoing wallpaper while the new one animates in — a ref
  // mutation here is unsafe since React can discard the render.
  if (timeOfDay !== lastTime) {
    setPreviousTime(lastTime);
    setLastTime(timeOfDay);
  }

  const [shouldPreloadOthers, setShouldPreloadOthers] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setShouldPreloadOthers(true), 1200);
    return () => clearTimeout(t);
  }, []);

  useEffect(() => {
    let idleTimer: ReturnType<typeof setTimeout> | null = null;
    const handleScroll = () => {
      if (rafRef.current !== null) return;
      rafRef.current = requestAnimationFrame(() => {
        const el = transformRef.current;
        if (!el) return;
        // Promote the layer only while the parallax is actively moving; a
        // permanent will-change pins GPU memory for the page's lifetime.
        el.style.willChange = "transform";
        el.style.transform = `translateY(${-(window.scrollY * parallaxSpeed)}px)`;
        if (idleTimer !== null) clearTimeout(idleTimer);
        idleTimer = setTimeout(() => {
          if (transformRef.current) {
            transformRef.current.style.willChange = "auto";
          }
        }, 150);
        rafRef.current = null;
      });
    };

    window.addEventListener("scroll", handleScroll, { passive: true });
    return () => {
      window.removeEventListener("scroll", handleScroll);
      if (idleTimer !== null) clearTimeout(idleTimer);
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    };
  }, [parallaxSpeed]);

  const wallpaper = WALLPAPERS[timeOfDay];

  return (
    <div ref={containerRef} className="relative h-full w-full overflow-hidden">
      {shouldPreloadOthers && (
        <div
          aria-hidden="true"
          className="pointer-events-none fixed left-0 top-0 h-px w-px overflow-hidden opacity-0"
        >
          {Object.entries(WALLPAPERS).flatMap(([t, webp]) =>
            t === timeOfDay
              ? []
              : [
                  <NextImage
                    key={t}
                    src={webp}
                    alt=""
                    width={1920}
                    height={1080}
                    sizes="100vw"
                    quality={WALLPAPER_IMAGE_QUALITY}
                    loading="eager"
                  />,
                ],
          )}
        </div>
      )}

      <div ref={transformRef} className="absolute inset-0 h-full w-full">
        <div className="pointer-events-none absolute inset-x-0 -top-20 z-10 hidden h-[30vh] bg-linear-to-b from-background to-transparent dark:block opacity-50" />
        <div className="pointer-events-none absolute inset-x-0 bottom-0 z-10 hidden h-[20vh] bg-linear-to-t from-background to-transparent dark:block" />

        {previousTime && (
          <div
            key={`prev-${previousTime}`}
            className="absolute inset-0 h-full w-full"
          >
            <ProgressiveImage
              webpSrc={WALLPAPERS[previousTime]}
              quality={WALLPAPER_IMAGE_QUALITY}
              alt="Hero wallpaper"
              className="object-cover"
              shouldHaveInitialFade={false}
              priority={false}
            />
          </div>
        )}

        <m.div
          key={timeOfDay}
          className="absolute inset-0 h-full w-full"
          initial={
            previousTime ? { clipPath: "circle(0% at 100% 50%)" } : false
          }
          animate={{ clipPath: "circle(150% at 100% 50%)" }}
          transition={{ duration: 0.5, ease: [0.65, 0, 0.35, 1] }}
          onAnimationComplete={() => setPreviousTime(null)}
        >
          <ProgressiveImage
            webpSrc={wallpaper}
            quality={WALLPAPER_IMAGE_QUALITY}
            alt="Hero wallpaper"
            className="object-cover"
            // LCP element: render immediately (no JS-gated opacity fade) so it
            // paints from SSR HTML as soon as bytes arrive, not after hydration.
            // Time-of-day transitions still animate via the wrapping m.div's clip-path.
            shouldHaveInitialFade={false}
            priority={true}
          />
        </m.div>
      </div>
    </div>
  );
}
