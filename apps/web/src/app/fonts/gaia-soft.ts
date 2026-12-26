import localFont from "next/font/local";

/** GAIA's own headline face: variable in weight, width (EXTD) and corner softness (SOFT). */
export const gaiaSoft = localFont({
  src: "./gaia-soft/GaiaSoftExtended.woff2",
  weight: "300 900",
  variable: "--font-gaia-soft",
  display: "swap",
  preload: true,
  fallback: ["system-ui", "sans-serif"],
});
