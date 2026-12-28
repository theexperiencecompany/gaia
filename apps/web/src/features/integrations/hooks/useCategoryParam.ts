import { ALL_CATEGORIES } from "@shared/integrations";
import { useCallback, useEffect, useState } from "react";

const CATEGORY_PARAM = "category";

/**
 * The picked category, kept in the page's address so a sign-in elsewhere or the back button
 * returns to it. Read after the first render: the public marketplace is prerendered without it.
 */
export function useCategoryParam(): [string, (category: string) => void] {
  const [category, setCategory] = useState(ALL_CATEGORIES);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    setCategory(params.get(CATEGORY_PARAM) ?? ALL_CATEGORIES);
  }, []);

  const pick = useCallback((next: string) => {
    setCategory(next);
    const url = new URL(window.location.href);
    if (next === ALL_CATEGORIES) url.searchParams.delete(CATEGORY_PARAM);
    else url.searchParams.set(CATEGORY_PARAM, next);
    window.history.replaceState(window.history.state, "", url);
  }, []);

  return [category, pick];
}
