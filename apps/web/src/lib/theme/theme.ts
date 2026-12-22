"use client";

import { useLayoutEffect, useSyncExternalStore } from "react";
import { PREFERS_LIGHT, THEME_STORAGE_KEY } from "@/lib/theme/bootScript";

export type Theme = "dark" | "light";
/** What the user picked: a theme, or whatever their device is set to. */
export type ThemePreference = Theme | "system";

const DEFAULT_THEME: Theme = "dark";
const DEFAULT_PREFERENCE: ThemePreference = "system";

/** The choice for this visit, when the browser blocks storage. */
let unsavedPreference: ThemePreference = DEFAULT_PREFERENCE;
const preferenceListeners = new Set<() => void>();

function getThemePreference(): ThemePreference {
  try {
    const stored = localStorage.getItem(THEME_STORAGE_KEY);
    return stored === "light" || stored === "dark"
      ? stored
      : DEFAULT_PREFERENCE;
  } catch {
    // Storage is blocked, so the choice lives in memory.
    return unsavedPreference;
  }
}

function applyPreference(): void {
  const preference = getThemePreference();
  const deviceTheme = matchMedia(PREFERS_LIGHT).matches ? "light" : "dark";
  const theme = preference === "system" ? deviceTheme : preference;
  document.documentElement.classList.remove("dark", "light");
  document.documentElement.classList.add(theme);
  for (const listener of preferenceListeners) listener();
}

/** Switch the page now and remember the choice on this device. */
export function setThemePreference(preference: ThemePreference): void {
  unsavedPreference = preference;
  try {
    localStorage.setItem(THEME_STORAGE_KEY, preference);
  } catch {
    // Storage is blocked: the choice still holds for this visit.
  }
  applyPreference();
}

function subscribeToPreference(onChange: () => void): () => void {
  preferenceListeners.add(onChange);
  return () => preferenceListeners.delete(onChange);
}

/** The user's choice, for the control that changes it. */
export function useThemePreference(): ThemePreference {
  return useSyncExternalStore(
    subscribeToPreference,
    getThemePreference,
    () => DEFAULT_PREFERENCE,
  );
}

function getTheme(): Theme {
  return document.documentElement.classList.contains("light")
    ? "light"
    : DEFAULT_THEME;
}

function subscribeToTheme(onChange: () => void): () => void {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributeFilter: ["class"] });
  return () => observer.disconnect();
}

/** The theme on screen, for the few things CSS cannot reach: canvases, maps and third-party theme props. */
export function useTheme(): Theme {
  return useSyncExternalStore(subscribeToTheme, getTheme, () => DEFAULT_THEME);
}

/**
 * Keep the page on the right theme after the boot script: when React rebuilds the document
 * (leaving the 404 page does), when the device switches, and when another tab changes the choice.
 */
export function useThemeSync(): void {
  useLayoutEffect(() => {
    applyPreference();
    const device = matchMedia(PREFERS_LIGHT);
    device.addEventListener("change", applyPreference);
    window.addEventListener("storage", applyPreference);
    return () => {
      device.removeEventListener("change", applyPreference);
      window.removeEventListener("storage", applyPreference);
    };
  }, []);
}
