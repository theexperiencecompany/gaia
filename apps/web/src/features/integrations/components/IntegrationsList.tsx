import { Skeleton } from "@heroui/react";
import type { MyIntegrationItem } from "@shared/api/generated";
import {
  byConnectionStateThenName,
  getCategoryLabel,
} from "@shared/integrations";
import type React from "react";
import { useEffect, useRef } from "react";
import { EmptyState } from "@/components/shared/EmptyState";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { useLayoutSidebar } from "@/stores/layoutStore";
import { useIntegrationModalActions } from "@/stores/uiStore";
import { APP_MARKETPLACE_PATH } from "../constants/connect";
import { useAddableApps } from "../hooks/useAddableApps";
import { useIntegrationsList } from "../hooks/useIntegrationsList";
import { useMarketplaceCategories } from "../hooks/useMarketplaceCategories";
import { CategoryFilter } from "./CategoryFilter";
import { IntegrationSection } from "./IntegrationSection";
import { IntegrationsBanner } from "./IntegrationsBanner";
import { MarketplaceSections } from "./MarketplaceSections";
import { MarketplaceTrail } from "./MarketplaceTrail";

// Distinct keys for the initial catalog placeholders (also serve as React keys).
const INTEGRATION_SKELETON_KEYS = [
  "int-a",
  "int-b",
  "int-c",
  "int-d",
  "int-e",
  "int-f",
];

interface NoIntegrationsFoundProps {
  searchQuery: string;
  selectedCategory: string;
  clearFilters: () => void;
  onAddMcpServer: () => void;
}

const NoIntegrationsFound: React.FC<NoIntegrationsFoundProps> = ({
  searchQuery,
  selectedCategory,
  clearFilters,
  onAddMcpServer,
}) => (
  <EmptyState
    title={
      searchQuery
        ? `No app called "${searchQuery}"`
        : `No ${getCategoryLabel(selectedCategory).toLowerCase()} apps`
    }
    description="Try another word, or add its MCP server yourself."
  >
    <div className="flex flex-wrap justify-center gap-2">
      <GaiaButton onPress={clearFilters} variant="default-soft" size="sm">
        Clear filters
      </GaiaButton>
      <GaiaButton onPress={onAddMcpServer} variant="default-soft" size="sm">
        Add MCP server
      </GaiaButton>
    </div>
  </EmptyState>
);

/** What the user has added, or everything they could. */
export type IntegrationsView = "mine" | "marketplace";

interface IntegrationsListProps {
  view: IntegrationsView;
  onIntegrationClick?: (integration: MyIntegrationItem) => void;
  searchQuery: string;
  selectedCategory: string;
  setSelectedCategory: (category: string) => void;
  clearFilters: () => void;
  firstIntegrationIdRef?: React.RefObject<string | null>;
}

function IntegrationsListHeader({
  view,
  isMine,
  isNavOpen,
  categories,
  selectedCategory,
  onCategoryChange,
  onAddMcpServer,
  trailRef,
}: Readonly<{
  view: IntegrationsView;
  isMine: boolean;
  isNavOpen: boolean;
  categories: ReturnType<typeof useMarketplaceCategories>;
  selectedCategory: string;
  onCategoryChange: (category: string) => void;
  onAddMcpServer: () => void;
  trailRef: React.RefObject<HTMLDivElement | null>;
}>) {
  return (
    <>
      <div className="my-8">
        <IntegrationsBanner view={view} onAddMcpServer={onAddMcpServer} />
      </div>
      {!isMine && (
        <div className="mb-6 scroll-mt-4" ref={trailRef}>
          <MarketplaceTrail
            category={selectedCategory}
            onCategoryChange={onCategoryChange}
          />
          {/* The open nav lists the categories; a phone's nav is closed over the page. */}
          <div className={`mt-4 ${isNavOpen ? "md:hidden" : ""}`}>
            <CategoryFilter
              categories={categories}
              selectedCategory={selectedCategory}
              onCategoryChange={onCategoryChange}
            />
          </div>
        </div>
      )}
    </>
  );
}

function IntegrationsCatalogEmpty({
  onAddMcpServer,
}: Readonly<{ onAddMcpServer: () => void }>) {
  return (
    <EmptyState
      pose="plug"
      title="Nothing connected yet"
      description="Connect an app and GAIA can start working in it."
      className="min-h-[70vh] justify-center"
    >
      <div className="flex flex-wrap justify-center gap-2">
        <LinkButton href={APP_MARKETPLACE_PATH} variant="primary">
          Browse marketplace
        </LinkButton>
        <GaiaButton variant="default-soft" onPress={onAddMcpServer}>
          Add MCP server
        </GaiaButton>
      </div>
    </EmptyState>
  );
}

export const IntegrationsList: React.FC<IntegrationsListProps> = ({
  view,
  onIntegrationClick,
  searchQuery,
  selectedCategory,
  setSelectedCategory,
  clearFilters,
  firstIntegrationIdRef,
}) => {
  const { openIntegrationModal } = useIntegrationModalActions();
  const isMine = view === "mine";
  const {
    isPending,
    handleConnect,
    filteredIntegrations,
    integrationsByCategory,
    searchOrderedCategories,
    integrationsInSelectedCategory,
    isAllCategories,
    showFilteredEmptyState,
    showCatalogEmptyState,
  } = useIntegrationsList({
    view,
    searchQuery,
    selectedCategory,
  });
  const firstFilteredId = filteredIntegrations[0]?.id ?? null;
  useEffect(() => {
    if (firstIntegrationIdRef) {
      firstIntegrationIdRef.current = firstFilteredId;
    }
  }, [firstIntegrationIdRef, firstFilteredId]);
  const addable = useAddableApps({
    enabled: !isMine,
    searchQuery,
    selectedCategory,
  });
  const categories = useMarketplaceCategories({ enabled: !isMine });
  const { isOpen: isNavOpen } = useLayoutSidebar();
  const trailRef = useRef<HTMLDivElement>(null);
  const shownCategory = useRef(selectedCategory);
  // A category is picked from the nav or from far down the page: its list starts at the top.
  useEffect(() => {
    if (shownCategory.current === selectedCategory) return;
    shownCategory.current = selectedCategory;
    trailRef.current?.scrollIntoView({ block: "start" });
  }, [selectedCategory]);

  const trimmedSearch = searchQuery.trim();
  const mineIntegrations = trimmedSearch
    ? filteredIntegrations
    : filteredIntegrations.toSorted(byConnectionStateThenName);
  const builtInByCategory = Object.fromEntries(
    searchOrderedCategories.map((category) => [
      category,
      integrationsByCategory[category] ?? [],
    ]),
  );
  const showNoMatches =
    showFilteredEmptyState && !addable.isSearching && addable.apps.length === 0;

  return (
    <div>
      {!showCatalogEmptyState && (
        <IntegrationsListHeader
          view={view}
          isMine={isMine}
          isNavOpen={isNavOpen}
          categories={categories}
          selectedCategory={selectedCategory}
          onCategoryChange={setSelectedCategory}
          onAddMcpServer={openIntegrationModal}
          trailRef={trailRef}
        />
      )}

      {/* The catalog is still loading — placeholders, never the empty state. */}
      {isPending && (
        <div className="flex flex-col gap-2">
          {INTEGRATION_SKELETON_KEYS.map((key) => (
            <Skeleton key={key} className="h-16 w-full rounded-2xl" />
          ))}
        </div>
      )}

      {showNoMatches && (
        <NoIntegrationsFound
          searchQuery={searchQuery}
          selectedCategory={selectedCategory}
          clearFilters={clearFilters}
          onAddMcpServer={openIntegrationModal}
        />
      )}

      {showCatalogEmptyState && (
        <IntegrationsCatalogEmpty onAddMcpServer={openIntegrationModal} />
      )}

      {isMine && (
        <IntegrationSection
          title="Your apps"
          integrations={mineIntegrations}
          onConnect={handleConnect}
          onIntegrationClick={onIntegrationClick}
        />
      )}

      {!isMine && !isPending && (
        <MarketplaceSections
          addable={addable}
          builtInByCategory={builtInByCategory}
          builtInListed={
            isAllCategories
              ? filteredIntegrations
              : integrationsInSelectedCategory
          }
          search={trimmedSearch}
          category={isAllCategories ? null : selectedCategory}
          onCategoryChange={setSelectedCategory}
          onConnect={handleConnect}
          onIntegrationClick={onIntegrationClick}
        />
      )}
    </div>
  );
};
