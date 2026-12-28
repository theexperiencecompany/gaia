import { isInUse, useIntegrationCatalog } from "@shared/integrations";
import { useMemo } from "react";
import type { IntegrationsView } from "../components/IntegrationsList";
import { isInMarketplace } from "../lib/inMarketplace";
import { useIntegrations } from "./useIntegrations";

interface UseIntegrationsListParams {
  view: IntegrationsView;
  searchQuery: string;
  selectedCategory: string;
}

export function useIntegrationsList({
  view,
  searchQuery,
  selectedCategory,
}: UseIntegrationsListParams) {
  const { integrations, isPending, connectIntegration } = useIntegrations();
  const listed = useMemo(
    () => integrations.filter(view === "mine" ? isInUse : isInMarketplace),
    [view, integrations],
  );
  const catalog = useIntegrationCatalog({
    integrations: listed,
    isPending,
    // Neither view lists the user's own apps apart.
    userId: undefined,
    searchQuery,
    selectedCategory,
  });

  const handleConnect = async (integrationId: string) => {
    try {
      await connectIntegration(integrationId);
    } catch (error) {
      console.error("Failed to connect integration:", error);
    }
  };

  return {
    ...catalog,
    isPending,
    handleConnect,
  };
}
