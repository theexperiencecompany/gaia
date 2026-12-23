import { useCallback, useRef, useState } from "react";

import { loadConversationPage } from "@/services/syncService";

interface InfiniteConversationsState {
  isLoadingMore: boolean;
  hasMore: boolean;
  currentPage: number;
  totalPages: number;
  error: string | null;
}

export const useInfiniteConversations = () => {
  const [state, setState] = useState<InfiniteConversationsState>({
    isLoadingMore: false,
    hasMore: true,
    currentPage: 1, // Page 1 is loaded by sync service
    totalPages: 1,
    error: null,
  });

  const loadingRef = useRef(false);

  const loadMoreConversations = useCallback(async () => {
    // Prevent concurrent loads
    if (loadingRef.current || !state.hasMore) return;

    loadingRef.current = true;
    setState((prev) => ({ ...prev, isLoadingMore: true, error: null }));

    try {
      const nextPage = state.currentPage + 1;
      const { hasMore, totalPages } = await loadConversationPage(nextPage);

      setState({
        isLoadingMore: false,
        hasMore,
        currentPage: nextPage,
        totalPages,
        error: null,
      });
    } catch (error) {
      console.error("[useInfiniteConversations] Failed to load more:", error);
      setState((prev) => ({
        ...prev,
        isLoadingMore: false,
        hasMore: false,
        error: "Failed to load more conversations",
      }));
    } finally {
      loadingRef.current = false;
    }
  }, [state.hasMore, state.currentPage]);

  const resetPagination = useCallback(() => {
    setState({
      isLoadingMore: false,
      hasMore: true,
      currentPage: 1,
      totalPages: 1,
      error: null,
    });
  }, []);

  return {
    loadMoreConversations,
    resetPagination,
    isLoadingMore: state.isLoadingMore,
    hasMore: state.hasMore,
    totalPages: state.totalPages,
    error: state.error,
  };
};
