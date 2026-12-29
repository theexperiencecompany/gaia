import { useMemo } from "react";
import type { MyIntegrationItem } from "../api/generated";
import { byConnectionStateThenName } from "./catalog";
import {
  ALL_CATEGORIES,
  CREATED_BY_YOU,
  getUniqueCategories,
  sortCategories,
} from "./categories";
import { useIntegrationSearch } from "./useIntegrationSearch";

interface IntegrationCatalogParams {
  integrations: MyIntegrationItem[];
  isPending: boolean;
  userId: string | undefined;
  searchQuery: string;
  selectedCategory: string;
}

/** The integrations page's lists: featured, the user's own and each category, searched and filtered. */
export function useIntegrationCatalog({
  integrations,
  isPending,
  userId,
  searchQuery,
  selectedCategory,
}: IntegrationCatalogParams) {
  const { filteredIntegrations } = useIntegrationSearch(
    integrations,
    searchQuery,
    selectedCategory,
  );

  const availableCategories = useMemo(() => {
    const sorted = sortCategories(getUniqueCategories(integrations));
    const hasCreatedByYou = integrations.some(
      (i) => userId !== undefined && i.createdBy === userId,
    );
    return hasCreatedByYou ? [CREATED_BY_YOU, ...sorted] : sorted;
  }, [integrations, userId]);

  const createdByYouIntegrations = useMemo(
    () =>
      filteredIntegrations.filter(
        (i) => userId !== undefined && i.createdBy === userId,
      ),
    [filteredIntegrations, userId],
  );

  const featuredIntegrations = useMemo(
    () => filteredIntegrations.filter((i) => i.isFeatured && i.available),
    [filteredIntegrations],
  );

  // A search keeps its own order, best match first.
  const integrationsByCategory = useMemo(() => {
    const grouped: Record<string, MyIntegrationItem[]> = {};
    for (const category of availableCategories) {
      const items = filteredIntegrations.filter((i) => i.category === category);
      grouped[category] = searchQuery.trim()
        ? items
        : items.sort(byConnectionStateThenName);
    }
    return grouped;
  }, [filteredIntegrations, availableCategories, searchQuery]);

  // While searching, the category holding the best match comes first.
  const searchOrderedCategories = useMemo(() => {
    const categories = availableCategories.filter(
      (category) => category !== CREATED_BY_YOU && category !== "custom",
    );
    if (!searchQuery.trim()) return categories;
    const firstMatchByCategory = new Map<string, number>();
    for (let i = 0; i < filteredIntegrations.length; i++) {
      const cat = filteredIntegrations[i].category;
      if (!firstMatchByCategory.has(cat)) firstMatchByCategory.set(cat, i);
    }
    const fallback = filteredIntegrations.length;
    return categories.sort(
      (a, b) =>
        (firstMatchByCategory.get(a) ?? fallback) -
        (firstMatchByCategory.get(b) ?? fallback),
    );
  }, [availableCategories, filteredIntegrations, searchQuery]);

  const integrationsInSelectedCategory = useMemo(
    () =>
      selectedCategory === CREATED_BY_YOU
        ? createdByYouIntegrations
        : filteredIntegrations.filter((i) => i.category === selectedCategory),
    [filteredIntegrations, selectedCategory, createdByYouIntegrations],
  );

  const hasResults =
    selectedCategory === CREATED_BY_YOU
      ? createdByYouIntegrations.length > 0
      : filteredIntegrations.length > 0;
  const isAllCategories = selectedCategory === ALL_CATEGORIES;

  return {
    filteredIntegrations,
    availableCategories,
    createdByYouIntegrations,
    featuredIntegrations,
    integrationsByCategory,
    searchOrderedCategories,
    integrationsInSelectedCategory,
    isAllCategories,
    showFilteredEmptyState:
      !isPending && !hasResults && (!!searchQuery || !isAllCategories),
    showCatalogEmptyState:
      !isPending && !hasResults && !searchQuery && integrations.length === 0,
    showFeatured:
      featuredIntegrations.length > 0 && !searchQuery && isAllCategories,
    showCreatedByYou: createdByYouIntegrations.length > 0 && isAllCategories,
  };
}
