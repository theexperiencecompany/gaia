import { ALL_CATEGORIES, isIntegrationCategory } from "@shared/integrations";
import {
  keepPreviousData,
  useInfiniteQuery,
  useQuery,
} from "@tanstack/react-query";
import { useAuth } from "@/features/auth/hooks/useAuth";
import { useDebouncedValue } from "@/hooks/ui/useDebouncedValue";
import { integrationsApi } from "../api/integrationsApi";
import { integrationKeys } from "../api/queryKeys";
import { APP_SEARCH_DEBOUNCE_MS } from "../constants/connect";

const APPS_STALE_MS = 60_000;

interface UseAddableAppsParams {
  enabled: boolean;
  searchQuery: string;
  selectedCategory: string;
  /** For the public marketplace: works signed out, and keeps the apps the user already added. */
  everything?: boolean;
}

/** The apps beyond the built-in ones: a few per category, or one list the server searches and pages. */
export function useAddableApps({
  enabled,
  searchQuery,
  selectedCategory,
  everything = false,
}: UseAddableAppsParams) {
  const { isAuthenticated } = useAuth();
  const typed = searchQuery.trim();
  const query = useDebouncedValue(typed, APP_SEARCH_DEBOUNCE_MS);
  const category = isIntegrationCategory(selectedCategory)
    ? selectedCategory
    : null;
  const isActive = enabled && (everything || isAuthenticated);
  // "Created by you" and a custom server's category hold none of these apps.
  const isListed =
    category !== null || (selectedCategory === ALL_CATEGORIES && typed !== "");

  const summary = useQuery({
    queryKey: integrationKeys.addableAppCategories(everything),
    queryFn: () => integrationsApi.getAddableAppCategories(everything),
    staleTime: APPS_STALE_MS,
    enabled: isActive,
  });

  const list = useInfiniteQuery({
    queryKey: integrationKeys.addableApps(query, category, everything),
    queryFn: ({ pageParam }) =>
      integrationsApi.getAddableApps(query, category, pageParam, everything),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => {
      const loaded = pages.reduce((sum, page) => sum + page.items.length, 0);
      return loaded < last.total ? loaded : undefined;
    },
    placeholderData: keepPreviousData,
    staleTime: APPS_STALE_MS,
    enabled: isActive && isListed && (category !== null || query !== ""),
  });

  const pages = isActive && isListed ? (list.data?.pages ?? []) : [];

  return {
    categories: summary.data?.categories ?? [],
    apps: pages.flatMap((page) => page.items),
    total: pages[0]?.total ?? 0,
    error: isListed ? list.error : summary.error,
    hasNextPage: isListed && list.hasNextPage,
    isFetchingNextPage: list.isFetchingNextPage,
    fetchNextPage: list.fetchNextPage,
    /** The answer for what is typed or picked is not in yet. */
    isSearching:
      isActive &&
      isListed &&
      (query !== typed || list.isPending || list.isPlaceholderData),
  };
}
