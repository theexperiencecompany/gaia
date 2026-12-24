"use client";

import { useEffect, useRef } from "react";
import ProgressiveImage from "@/components/ui/ProgressiveImage";
import { WALLPAPER_IMAGE_QUALITY } from "../../../../../image-qualities.mjs";

const PARALLAX_SPEED = 0.3;

export default function HeroImage() {
  const transformRef = useRef<HTMLDivElement>(null);
  const rafRef = useRef<number | null>(null);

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
        el.style.transform = `translateY(${-(window.scrollY * PARALLAX_SPEED)}px)`;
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
  }, []);

  return (
    <div className="relative h-full w-full overflow-hidden">
      <div ref={transformRef} className="absolute inset-0 h-full w-full">
        <div className="pointer-events-none absolute inset-x-0 -top-20 z-10 hidden h-[30vh] bg-linear-to-b from-background to-transparent dark:block opacity-50" />
        <div className="pointer-events-none absolute inset-x-0 bottom-0 z-10 hidden h-[20vh] bg-linear-to-t from-background to-transparent dark:block" />

        <ProgressiveImage
          webpSrc="/images/wallpapers/bands_gradient_1.webp"
          quality={WALLPAPER_IMAGE_QUALITY}
          alt="Hero wallpaper"
        />
      </div>
    </div>
  );
}
