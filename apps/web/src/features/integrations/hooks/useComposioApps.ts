import { ALL_CATEGORIES, isIntegrationCategory } from "@shared/integrations";
import { keepPreviousData, useInfiniteQuery } from "@tanstack/react-query";
import { useAuth } from "@/features/auth/hooks/useAuth";
import { useDebouncedValue } from "@/hooks/ui/useDebouncedValue";
import { integrationsApi } from "../api/integrationsApi";
import { integrationKeys } from "../api/queryKeys";
import { COMPOSIO_SEARCH_DEBOUNCE_MS } from "../constants/connect";

interface UseComposioAppsParams {
  enabled: boolean;
  searchQuery: string;
  selectedCategory: string;
}

/** The Composio apps still to add, searched and paged by the server. */
export function useComposioApps({
  enabled,
  searchQuery,
  selectedCategory,
}: UseComposioAppsParams) {
  const { isAuthenticated } = useAuth();
  const typed = searchQuery.trim();
  const query = useDebouncedValue(typed, COMPOSIO_SEARCH_DEBOUNCE_MS);
  const category = isIntegrationCategory(selectedCategory)
    ? selectedCategory
    : null;
  // "Created by you" and a custom server's category hold no Composio app.
  const isShown = category !== null || selectedCategory === ALL_CATEGORIES;
  const isActive = enabled && isAuthenticated;

  const result = useInfiniteQuery({
    queryKey: integrationKeys.composioApps(query, category),
    queryFn: ({ pageParam }) =>
      integrationsApi.getComposioApps(query, category, pageParam),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => {
      const loaded = pages.reduce((sum, page) => sum + page.items.length, 0);
      return loaded < last.total ? loaded : undefined;
    },
    placeholderData: keepPreviousData,
    staleTime: 60_000,
    enabled: isActive,
  });

  const pages = isActive && isShown ? (result.data?.pages ?? []) : [];

  return {
    apps: pages.flatMap((page) => page.items),
    total: pages[0]?.total ?? 0,
    categories: result.data?.pages[0]?.categories ?? [],
    error: isShown ? result.error : null,
    hasNextPage: isShown && result.hasNextPage,
    isFetchingNextPage: result.isFetchingNextPage,
    fetchNextPage: result.fetchNextPage,
    /** The answer for what is typed is not in yet. */
    isSearching:
      isActive &&
      isShown &&
      (query !== typed || result.isPending || result.isPlaceholderData),
  };
}
