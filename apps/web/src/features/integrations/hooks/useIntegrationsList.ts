import { useIntegrationCatalog } from "@shared/integrations";
import { useMemo } from "react";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import type { IntegrationsView } from "../components/IntegrationsList";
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
  const userId = useCurrentUser()?.user_id;
  const listed = useMemo(
    () =>
      view === "mine"
        ? integrations.filter(
            ({ connectionState, source }) =>
              connectionState !== "disconnected" || source === "custom",
          )
        : integrations,
    [view, integrations],
  );
  const catalog = useIntegrationCatalog({
    integrations: listed,
    isPending,
    userId,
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
    // Featured is for finding an app, not for the ones already in use.
    showFeatured: catalog.showFeatured && view === "marketplace",
    isPending,
    handleConnect,
  };
}
