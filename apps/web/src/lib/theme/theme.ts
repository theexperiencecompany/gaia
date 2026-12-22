import { useSyncExternalStore } from "react";

export type Theme = "dark" | "light";

const DEFAULT_THEME: Theme = "dark";
const STORAGE_KEY = "gaia-theme";

/** Runs before first paint, so a light-theme reload never flashes dark; storage can throw when cookies are blocked. */
export const THEME_BOOT_SCRIPT = `try{if(localStorage.getItem("${STORAGE_KEY}")==="light"){document.documentElement.classList.replace("dark","light")}}catch{}`;

export function getTheme(): Theme {
  return document.documentElement.classList.contains("light")
    ? "light"
    : DEFAULT_THEME;
}

/** Switch the page now and remember the choice for the next load on this device. */
export function setTheme(theme: Theme): void {
  document.documentElement.classList.remove("dark", "light");
  document.documentElement.classList.add(theme);
  localStorage.setItem(STORAGE_KEY, theme);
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
