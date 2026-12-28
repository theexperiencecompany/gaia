import { ALL_CATEGORIES } from "@shared/integrations";
import { useSyncExternalStore } from "react";

const CATEGORY_PARAM = "category";
/** replaceState tells nobody, so a pick says so itself. */
const PICKED_EVENT = "integrations:category-picked";

function subscribe(onChange: () => void) {
  window.addEventListener(PICKED_EVENT, onChange);
  window.addEventListener("popstate", onChange);
  return () => {
    window.removeEventListener(PICKED_EVENT, onChange);
    window.removeEventListener("popstate", onChange);
  };
}

const read = () =>
  new URLSearchParams(window.location.search).get(CATEGORY_PARAM) ??
  ALL_CATEGORIES;

function pick(next: string) {
  const url = new URL(window.location.href);
  if (next === ALL_CATEGORIES) url.searchParams.delete(CATEGORY_PARAM);
  else url.searchParams.set(CATEGORY_PARAM, next);
  window.history.replaceState(window.history.state, "", url);
  window.dispatchEvent(new Event(PICKED_EVENT));
}

/**
 * The picked category, kept in the page's address so a sign-in elsewhere or the back button
 * returns to it, and so the left nav and the page show the same one. The public marketplace is
 * prerendered without it.
 */
export function useCategoryParam(): [string, (category: string) => void] {
  return [useSyncExternalStore(subscribe, read, () => ALL_CATEGORIES), pick];
}
