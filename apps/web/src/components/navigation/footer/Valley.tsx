import Image from "next/image";
import type { ReactNode } from "react";

import { WALLPAPER_IMAGE_QUALITY } from "../../../../image-qualities.mjs";

/** Slow at both ends, so no line shows where the page stops and the sky begins. */
const EASED = [
  [0, 0],
  [0.12, 0.01],
  [0.24, 0.05],
  [0.36, 0.14],
  [0.48, 0.3],
  [0.6, 0.52],
  [0.72, 0.74],
  [0.84, 0.91],
  [1, 1],
] as const;
const shades = (from: string, over: string) =>
  EASED.map(
    ([at, shown]) => `rgb(0 0 0 / ${shown}) calc(${from} + ${over} * ${at})`,
  ).join(", ");
/** The bottom only fades on a phone, whose footer is taller than the photo. */
const ENDS = "#000 calc(100% - 14rem), rgb(0 0 0 / var(--ground)) 100%";
const SKY = `linear-gradient(${shades("0rem", "var(--melt)")}, ${ENDS})`;
/** The hill stays out of the melting sky, where showing it twice would show. */
const HILL = `linear-gradient(${shades("var(--melt) * 0.7", "var(--melt) * 0.3")}, ${ENDS})`;

/** The valley's own light, reaching further up than the photo does, so the page is never cut from the sky. */
const GLOW = {
  background:
    "linear-gradient(98deg, rgb(86 140 190 / 0.5) 0%, rgb(150 160 205 / 0.42) 42%, rgb(240 200 178 / 0.5) 68%, rgb(250 206 130 / 0.5) 100%)",
  maskImage: `linear-gradient(${shades("0rem", "26rem")}, #000 26rem, transparent 100%)`,
};

const DUSK_HEIGHT = "32.5rem";
/** On a dark page the sun is down: night at the top, the last light along the ridge and where it went. */
const DUSK_SKY = {
  backgroundImage: [
    "radial-gradient(52% 30% at 61% 84%, rgb(255 186 128 / 0.8), rgb(250 166 120 / 0.56) 22%, rgb(222 134 118 / 0.32) 45%, rgb(160 112 130 / 0.12) 70%, transparent)",
    "linear-gradient(transparent, rgb(4 12 26 / 0.5) 26%, rgb(8 26 52) 48%, rgb(18 48 84) 64%, rgb(40 80 120) 78%, rgb(74 114 150) 90%)",
    // On a wide page the hills start lower: the last colour goes on until they do.
    `linear-gradient(transparent ${DUSK_HEIGHT}, rgb(74 114 150) ${DUSK_HEIGHT})`,
  ].join(", "),
  backgroundSize: `100% ${DUSK_HEIGHT}, 100% ${DUSK_HEIGHT}, 100% 100%`,
  backgroundRepeat: "no-repeat",
};

/**
 * One box for both pictures: the hill is cut from the photo, so it has to land exactly on
 * itself. Wider than the page, so that the pines keep their place among the letters: over
 * the end of the last one, never the whole of it. --above is how far it reaches up behind the end of the page.
 */
const PLACE =
  "pointer-events-none absolute inset-x-0 -top-(--above) h-184 w-full max-w-none sm:-left-[9.3%] sm:h-[calc(100%+var(--above))] sm:w-[125%]";
const PHOTO =
  "select-none object-cover object-[57%_40%] sm:object-[52%_20%] lg:object-[50%_20%]";
const SIZE = {
  width: 1672,
  height: 941,
  sizes: "(min-width: 640px) 125vw, 300vw",
  quality: WALLPAPER_IMAGE_QUALITY,
};

/** The valley's sky, reaching up behind the end of the page. Under everything, so it never covers a word or a button there. */
export function ValleySky() {
  return (
    <div className="pointer-events-none absolute inset-0 -z-10">
      <div
        className="absolute inset-x-0 -top-64 h-168 dark:hidden"
        style={GLOW}
      />
      <div
        className="absolute inset-x-0 -top-76 hidden h-168 dark:block"
        style={DUSK_SKY}
      />
    </div>
  );
}

/** The valley growing out of the page, with its children standing behind the pines of the near hill. */
export function Valley({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <>
      <div className="absolute inset-x-0 top-68 bottom-0 bg-[#04202a] sm:hidden" />
      <Image
        {...SIZE}
        src="/images/wallpapers/ethereal_alpine_valley.webp"
        alt=""
        className={`${PLACE} ${PHOTO} dark:hidden`}
        style={{ maskImage: SKY }}
      />
      <Image
        {...SIZE}
        src="/images/wallpapers/ethereal_alpine_valley_dusk.webp"
        alt=""
        className={`${PLACE} ${PHOTO} hidden dark:block`}
        style={{ maskImage: `linear-gradient(${ENDS})` }}
      />
      <div className="relative">{children}</div>
      <Image
        {...SIZE}
        src="/images/wallpapers/ethereal_alpine_valley_near.webp"
        alt=""
        className={`${PLACE} ${PHOTO}`}
        style={{ maskImage: HILL }}
      />
    </>
  );
}
