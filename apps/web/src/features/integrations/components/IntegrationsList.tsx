import { Skeleton } from "@heroui/react";
import type React from "react";
import { EmptyState } from "@/components/shared/EmptyState";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useIntegrationModalActions } from "@/stores/uiStore";
import { getCategoryLabel } from "../constants/categories";
import { useIntegrationsList } from "../hooks/useIntegrationsList";
import { CategoryFilter } from "./CategoryFilter";
import { IntegrationSection } from "./IntegrationSection";
import { IntegrationsBanner } from "./IntegrationsBanner";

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

interface IntegrationsListProps {
  onIntegrationClick?: (integrationId: string) => void;
  searchQuery: string;
  selectedCategory: string;
  setSelectedCategory: (category: string) => void;
  clearFilters: () => void;
}

export const IntegrationsList: React.FC<IntegrationsListProps> = ({
  onIntegrationClick,
  searchQuery,
  selectedCategory,
  setSelectedCategory,
  clearFilters,
}) => {
  const { openIntegrationModal } = useIntegrationModalActions();
  const {
    isPending,
    handleConnect,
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
    searchQuery,
    selectedCategory,
    onIntegrationClick,
  });

  return (
    <div>
      <div className="my-8">
        <IntegrationsBanner onAddMcpServer={openIntegrationModal} />
      </div>

      <div className="mb-6">
        <CategoryFilter
          categories={availableCategories}
          selectedCategory={selectedCategory}
          onCategoryChange={setSelectedCategory}
        />
      </div>

      {/* The catalog is still loading — placeholders, never the empty state. */}
      {isPending && (
        <div className="flex flex-col gap-2">
          {INTEGRATION_SKELETON_KEYS.map((key) => (
            <Skeleton key={key} className="h-16 w-full rounded-2xl" />
          ))}
        </div>
      )}

      {/* No Results State */}
      {showFilteredEmptyState && (
        <NoIntegrationsFound
          searchQuery={searchQuery}
          selectedCategory={selectedCategory}
          clearFilters={clearFilters}
        />
      )}

      {showCatalogEmptyState && (
        <EmptyState
          pose="plug"
          title="No apps to connect yet"
          description="New ones show up here."
        />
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

      {showCreatedByYou && (
        <IntegrationSection
          title="Created by You"
          integrations={createdByYouIntegrations}
          onConnect={handleConnect}
          onIntegrationClick={onIntegrationClick}
        />
      )}

      {isAllCategories ? (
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
      )}
    </div>
  );
};
