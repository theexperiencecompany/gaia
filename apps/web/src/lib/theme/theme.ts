"use client";

import { useLayoutEffect, useSyncExternalStore } from "react";
import { THEME_STORAGE_KEY } from "@/lib/theme/bootScript";

export type Theme = "dark" | "light";

const DEFAULT_THEME: Theme = "dark";
export function getTheme(): Theme {
  return document.documentElement.classList.contains("light")
    ? "light"
    : DEFAULT_THEME;
}

function applyTheme(theme: Theme): void {
  document.documentElement.classList.remove("dark", "light");
  document.documentElement.classList.add(theme);
}

function storedTheme(): string | null {
  try {
    return localStorage.getItem(THEME_STORAGE_KEY);
  } catch {
    // Storage is blocked, so nothing was ever saved.
    return null;
  }
}

/** Switch the page now and remember the choice for the next load on this device. */
export function setTheme(theme: Theme): void {
  applyTheme(theme);
  try {
    localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // Storage is blocked: the theme still holds for this visit.
  }
}

function subscribe(onChange: () => void): () => void {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributeFilter: ["class"] });
  return () => observer.disconnect();
}

/** The theme on screen, for the few things CSS cannot reach: canvases, maps and third-party theme props. */
export function useTheme(): Theme {
  return useSyncExternalStore(subscribe, getTheme, () => DEFAULT_THEME);
}

/** Put light back when React rebuilds the document, as leaving the 404 page does; the boot script only runs on a load. */
export function useStoredTheme(): void {
  useLayoutEffect(() => {
    if (storedTheme() === "light") applyTheme("light");
  }, []);
}
