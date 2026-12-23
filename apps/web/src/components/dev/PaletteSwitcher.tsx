"use client";

import dynamic from "next/dynamic";

// Resolved only in development, so a production build never references the tweaker.
const ThemeTweaker =
  process.env.NODE_ENV === "development"
    ? dynamic(
        () =>
          import("@/features/theme-tweaker/ThemeTweaker").then((m) => ({
            default: m.ThemeTweaker,
          })),
        { ssr: false },
      )
    : null;

export function PaletteSwitcher() {
  // Screenshots and e2e must see the page, not the tool.
  if (
    !ThemeTweaker ||
    (typeof navigator !== "undefined" && navigator.webdriver)
  )
    return null;
  return <ThemeTweaker />;
}
