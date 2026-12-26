import {
  keepPreviousData,
  useInfiniteQuery,
  useQuery,
} from "@tanstack/react-query";
import { useEffect, useState } from "react";
import {
  fetchCommunity,
  fetchPublicIntegration,
} from "../api/integrations-api";

const SEARCH_DEBOUNCE_MS = 300;

/** The words typed, once the typing pauses: the server does this search. */
function useSettled(value: string): string {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [value]);
  return settled;
}

/** Integrations other people made and shared, most added first. */
export function useCommunity(typed: string, category: string) {
  const search = useSettled(typed.trim());
  const query = useInfiniteQuery({
    queryKey: ["community-integrations", search, category],
    queryFn: ({ pageParam }) =>
      fetchCommunity({ search, category, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (last, _pages, offset) =>
      last.has_more ? offset + last.integrations.length : undefined,
    placeholderData: keepPreviousData,
  });
  return {
    ...query,
    integrations: query.data?.pages.flatMap((page) => page.integrations) ?? [],
  };
}

export const usePublicIntegration = (slug: string | undefined) =>
  useQuery({
    queryKey: ["community-integrations", "one", slug],
    queryFn: () => fetchPublicIntegration(slug ?? ""),
    enabled: !!slug,
  });
