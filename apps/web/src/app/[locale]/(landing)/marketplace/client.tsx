"use client";

import { Pagination } from "@heroui/react";
import { useSearchParams } from "next/navigation";
import {
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { integrationsApi } from "@/features/integrations/api/integrationsApi";
import { IntegrationsFilters } from "@/features/integrations/components/IntegrationsFilters";
import {
  PublicIntegrationCard,
  PublicIntegrationCardSkeletonGrid,
} from "@/features/integrations/components/PublicIntegrationCard";
import type { CommunityIntegration } from "@/features/integrations/types";

const ITEMS_PER_PAGE = 18;

export function IntegrationsPageClient() {
  const searchParams = useSearchParams();
  const [integrations, setIntegrations] = useState<CommunityIntegration[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [isFiltering, setIsFiltering] = useState(false);
  const [total, setTotal] = useState(0);
  const [currentPage, setCurrentPage] = useState(1);
  const [filters, setFilters] = useState<{
    search: string;
    category: string;
    sort: "popular" | "recent" | "name";
  }>({
    search: searchParams.get("search") || "",
    category: searchParams.get("category") || "all",
    sort: "popular",
  });
  const isInitialMount = useRef(true);
  const hasRefreshed = useRef(false);

  // Native integrations state (fetched once, filtered client-side)
  const [nativeIntegrations, setNativeIntegrations] = useState<
    CommunityIntegration[]
  >([]);
  const [, setNativeLoading] = useState(false);
  const nativeFetched = useRef(false);

  const totalPages = useMemo(() => Math.ceil(total / ITEMS_PER_PAGE), [total]);
  const pageNumbers = useMemo(
    () => Array.from({ length: totalPages }, (_, idx) => idx + 1),
    [totalPages],
  );

  const loadIntegrations = useCallback(
    async (page: number, showFilteringSkeleton = false) => {
      setIsLoading(true);
      if (showFilteringSkeleton) {
        setIsFiltering(true);
      }
      try {
        const response = await integrationsApi.getCommunityIntegrations({
          sort: filters.sort,
          category: filters.category === "all" ? undefined : filters.category,
          search: filters.search || undefined,
          limit: ITEMS_PER_PAGE,
          offset: (page - 1) * ITEMS_PER_PAGE,
        });

        setIntegrations(response.integrations);
        setTotal(response.total);
      } catch (error) {
        console.error("Failed to load integrations:", error);
      } finally {
        setIsLoading(false);
        setIsFiltering(false);
      }
    },
    [filters],
  );

  const loadNativeIntegrations = useCallback(async () => {
    if (nativeFetched.current) return;
    nativeFetched.current = true;
    setNativeLoading(true);
    try {
      const result = await integrationsApi.getNativeIntegrations();
      setNativeIntegrations(result);
    } catch (error) {
      console.error("Failed to load native integrations:", error);
      nativeFetched.current = false;
    } finally {
      setNativeLoading(false);
    }
  }, []);

  // Load native integrations on mount
  useEffect(() => {
    loadNativeIntegrations();
  }, [loadNativeIntegrations]);

  // Client-side filtering for native integrations
  const filteredNativeIntegrations = useMemo(() => {
    return nativeIntegrations.filter((i) => {
      const matchesCategory =
        filters.category === "all" || i.category === filters.category;
      const q = filters.search.toLowerCase();
      const matchesSearch =
        !filters.search ||
        i.name.toLowerCase().includes(q) ||
        i.description.toLowerCase().includes(q);
      return matchesCategory && matchesSearch;
    });
  }, [filters.category, filters.search, nativeIntegrations]);

  // Handle ?refresh=true query parameter
  useEffect(() => {
    if (typeof window === "undefined" || hasRefreshed.current) return;
    const params = new URLSearchParams(window.location.search);
    if (params.get("refresh") === "true") {
      hasRefreshed.current = true;
      loadIntegrations(1, false);
      window.history.replaceState({}, "", "/marketplace");
    }
  }, [loadIntegrations]);

  // Load when filters change - reset to page 1
  useEffect(() => {
    if (isInitialMount.current) {
      isInitialMount.current = false;
      loadIntegrations(1, false);
    } else {
      setCurrentPage(1);
      loadIntegrations(1, true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filters.search, filters.category, filters.sort]);

  // Handle page change
  const handlePageChange = (page: number) => {
    setCurrentPage(page);
    loadIntegrations(page, false);
    window.scrollTo({ top: 400, behavior: "smooth" });
  };

  const handleFilterChange = (newFilters: {
    search?: string;
    category?: string;
    sort?: string;
  }) => {
    setFilters((prev) => ({
      ...prev,
      ...newFilters,
      sort: (newFilters.sort as "popular" | "recent" | "name") || prev.sort,
    }));
  };

  const showSkeletons = isLoading && (integrations.length === 0 || isFiltering);

  const displayLoading = showSkeletons;
  const displayTotal = filteredNativeIntegrations.length + total;

  let results: ReactNode;
  if (displayLoading) {
    results = (
      <div className="grid grid-cols-1 gap-6 md:grid-cols-2 lg:grid-cols-3">
        <PublicIntegrationCardSkeletonGrid count={6} />
      </div>
    );
  } else if (
    filteredNativeIntegrations.length === 0 &&
    integrations.length === 0
  ) {
    results = (
      <div className="py-20 text-center">
        <p className="text-ink-muted">No integrations found</p>
        <p className="mt-2 text-sm text-ink-faint">
          Try adjusting your search or filters
        </p>
      </div>
    );
  } else {
    results = (
      <>
        <div className="grid grid-cols-1 gap-6 md:grid-cols-2 lg:grid-cols-3">
          {/* Native integrations are not paginated by the community endpoint,
                  so show them once on the first page instead of re-pinning them
                  on top of every page. */}
          {currentPage === 1 &&
            filteredNativeIntegrations.map((integration) => (
              <PublicIntegrationCard
                key={integration.integrationId}
                integration={integration}
              />
            ))}
          {integrations.map((integration) => (
            <PublicIntegrationCard
              key={integration.integrationId}
              integration={integration}
            />
          ))}
        </div>

        {/* Pagination — community only */}
        {totalPages > 1 && (
          <div className="mt-12 flex justify-center">
            <Pagination>
              <Pagination.Content>
                <Pagination.Item>
                  <Pagination.Previous
                    isDisabled={currentPage <= 1}
                    onPress={() => handlePageChange(currentPage - 1)}
                  >
                    <Pagination.PreviousIcon />
                  </Pagination.Previous>
                </Pagination.Item>
                {pageNumbers.map((pageNumber) => (
                  <Pagination.Item key={pageNumber}>
                    <Pagination.Link
                      isActive={currentPage === pageNumber}
                      onPress={() => handlePageChange(pageNumber)}
                    >
                      {pageNumber}
                    </Pagination.Link>
                  </Pagination.Item>
                ))}
                <Pagination.Item>
                  <Pagination.Next
                    isDisabled={currentPage >= totalPages}
                    onPress={() => handlePageChange(currentPage + 1)}
                  >
                    <Pagination.NextIcon />
                  </Pagination.Next>
                </Pagination.Item>
              </Pagination.Content>
            </Pagination>
          </div>
        )}
      </>
    );
  }

  return (
    <>
      <IntegrationsFilters
        onFilterChange={handleFilterChange}
        category={filters.category}
        initialFilters={{ search: filters.search, sort: filters.sort }}
      />

      {displayLoading && (
        <p className="mb-6 text-sm text-ink-faint">Loading...</p>
      )}
      {!displayLoading && (
        <p className="mb-6 text-sm text-ink-faint">
          {displayTotal} integration{displayTotal !== 1 ? "s" : ""} found
        </p>
      )}

      {results}
    </>
  );
}
