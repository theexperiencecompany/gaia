import { Skeleton } from "@heroui/react";
import {
  byConnectionStateThenName,
  getCategoryLabel,
  sortCategories,
} from "@shared/integrations";
import type React from "react";
import { EmptyState } from "@/components/shared/EmptyState";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { useIntegrationModalActions } from "@/stores/uiStore";
import { APP_MARKETPLACE_PATH } from "../constants/connect";
import { useComposioApps } from "../hooks/useComposioApps";
import { useIntegrationsList } from "../hooks/useIntegrationsList";
import { CategoryFilter } from "./CategoryFilter";
import { IntegrationSection } from "./IntegrationSection";
import { IntegrationsBanner } from "./IntegrationsBanner";
import { MoreAppsSection } from "./MoreAppsSection";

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
}

const NoIntegrationsFound: React.FC<NoIntegrationsFoundProps> = ({
  searchQuery,
  selectedCategory,
  clearFilters,
}) => (
  <EmptyState
    title={
      searchQuery
        ? `No app called "${searchQuery}"`
        : `No ${getCategoryLabel(selectedCategory).toLowerCase()} apps`
    }
    description="Try another word, or look through all of them."
  >
    <GaiaButton onPress={clearFilters} variant="default-soft" size="sm">
      Clear filters
    </GaiaButton>
  </EmptyState>
);

/** What the user has added, or everything they could. */
export type IntegrationsView = "mine" | "marketplace";

interface IntegrationsListProps {
  view: IntegrationsView;
  onIntegrationClick?: (integrationId: string) => void;
  searchQuery: string;
  selectedCategory: string;
  setSelectedCategory: (category: string) => void;
  clearFilters: () => void;
}

export const IntegrationsList: React.FC<IntegrationsListProps> = ({
  view,
  onIntegrationClick,
  searchQuery,
  selectedCategory,
  setSelectedCategory,
  clearFilters,
}) => {
  const { openIntegrationModal } = useIntegrationModalActions();
  const isMine = view === "mine";
  const {
    isPending,
    handleConnect,
    filteredIntegrations,
    availableCategories,
    createdByYouIntegrations,
    featuredIntegrations,
    integrationsByCategory,
    searchOrderedCategories,
    integrationsInSelectedCategory,
    isAllCategories,
    showFilteredEmptyState,
    showCatalogEmptyState,
    showFeatured,
    showCreatedByYou,
  } = useIntegrationsList({
    view,
    searchQuery,
    selectedCategory,
  });
  const composio = useComposioApps({
    enabled: !isMine,
    searchQuery,
    selectedCategory,
  });
  const categories = sortCategories([
    ...new Set([...availableCategories, ...composio.categories]),
  ]);

  return (
    <div>
      {!showCatalogEmptyState && (
        <>
          <div className="my-8">
            <IntegrationsBanner
              view={view}
              onAddMcpServer={openIntegrationModal}
            />
          </div>
          {!isMine && (
            <div className="mb-6">
              <CategoryFilter
                categories={categories}
                selectedCategory={selectedCategory}
                onCategoryChange={setSelectedCategory}
              />
            </div>
          )}
        </>
      )}

      {/* The catalog is still loading — placeholders, never the empty state. */}
      {isPending && (
        <div className="flex flex-col gap-2">
          {INTEGRATION_SKELETON_KEYS.map((key) => (
            <Skeleton key={key} className="h-16 w-full rounded-2xl" />
          ))}
        </div>
      )}

      {/* No Results State */}
      {showFilteredEmptyState &&
        !composio.isSearching &&
        composio.apps.length === 0 && (
          <NoIntegrationsFound
            searchQuery={searchQuery}
            selectedCategory={selectedCategory}
            clearFilters={clearFilters}
          />
        )}

      {showCatalogEmptyState && (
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
            <GaiaButton variant="default-soft" onPress={openIntegrationModal}>
              Add MCP server
            </GaiaButton>
          </div>
        </EmptyState>
      )}

      {/* Featured Section */}
      {showFeatured && (
        <IntegrationSection
          title="Featured"
          integrations={featuredIntegrations}
          chipColor="primary"
          onConnect={handleConnect}
          onIntegrationClick={onIntegrationClick}
        />
      )}

      {isMine && (
        <IntegrationSection
          title="Your apps"
          integrations={
            searchQuery.trim()
              ? filteredIntegrations
              : filteredIntegrations.toSorted(byConnectionStateThenName)
          }
          onConnect={handleConnect}
          onIntegrationClick={onIntegrationClick}
        />
      )}

      {!isMine && showCreatedByYou && (
        <IntegrationSection
          title="Created by You"
          integrations={createdByYouIntegrations}
          onConnect={handleConnect}
          onIntegrationClick={onIntegrationClick}
        />
      )}

      {!isMine &&
        (isAllCategories ? (
          // Excludes "created_by_you" (shown above) and "custom" (shown there when
          // createdBy is set). Assumes every user-created integration has createdBy —
          // if missing, it would appear in both sections.
          searchOrderedCategories.map((category) => (
            <IntegrationSection
              key={category}
              title={getCategoryLabel(category)}
              integrations={integrationsByCategory[category] ?? []}
              onConnect={handleConnect}
              onIntegrationClick={onIntegrationClick}
            />
          ))
        ) : (
          <IntegrationSection
            title={getCategoryLabel(selectedCategory)}
            integrations={integrationsInSelectedCategory}
            onConnect={handleConnect}
            onIntegrationClick={onIntegrationClick}
          />
        ))}

      {!isMine && <MoreAppsSection composio={composio} />}
    </div>
  );
};
