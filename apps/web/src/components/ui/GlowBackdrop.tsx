import Image from "next/image";
import type { ReactNode } from "react";
import { getImageDimensions } from "@/lib/imageDimensions";
import { cn } from "@/lib/utils";

/** The glow wallpapers' light versions, transparent where the original is black (scripts/generate-light-glows.mjs). */
const LIGHT_GLOWS = {
  bands: "/images/wallpapers/bands_gradient_1_light.webp",
  bandsLow: "/images/wallpapers/bands_gradient_black_light.webp",
  footer: "/images/wallpapers/subtle_glow_deep_blues_light.webp",
} as const;

interface GlowBackdropProps {
  readonly glow: keyof typeof LIGHT_GLOWS;
  /** The dark theme's own wallpaper. */
  readonly children: ReactNode;
  /** For the light picture, when the dark one is not a plain cover. */
  readonly className?: string;
}

/**
 * A glow wallpaper that is light on black in dark and light on the page in light.
 * The page shows through, so what sits on it keeps the page's own text colours: no on-media.
 */
export function GlowBackdrop({ glow, children, className }: GlowBackdropProps) {
  const src = LIGHT_GLOWS[glow];
  const { width, height } = getImageDimensions(src);
  return (
    <>
      <div className="show-on-dark pointer-events-none absolute inset-0">
        {children}
      </div>
      <Image
        src={src}
        alt=""
        width={width}
        height={height}
        sizes="100vw"
        className={cn(
          "show-on-light pointer-events-none absolute inset-0 h-full w-full select-none object-cover",
          className,
        )}
      />
    </>
  );
}
