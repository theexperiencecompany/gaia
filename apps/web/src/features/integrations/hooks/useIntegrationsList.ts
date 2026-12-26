import { useIntegrationCatalog, usesBearerAuth } from "@shared/integrations";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { useIntegrations } from "./useIntegrations";

interface UseIntegrationsListParams {
  searchQuery: string;
  selectedCategory: string;
  onIntegrationClick?: (integrationId: string) => void;
}

export function useIntegrationsList({
  searchQuery,
  selectedCategory,
  onIntegrationClick,
}: UseIntegrationsListParams) {
  const { integrations, isPending, connectIntegration } = useIntegrations();
  const userId = useCurrentUser()?.user_id;
  const catalog = useIntegrationCatalog({
    integrations,
    isPending,
    userId,
    searchQuery,
    selectedCategory,
  });

  const handleConnect = async (integrationId: string) => {
    const integration = integrations.find((i) => i.id === integrationId);
    // API-key (bearer) integrations collect their key in the detail sidebar —
    // open it instead of connecting directly (same as clicking the row).
    if (integration && usesBearerAuth(integration)) {
      onIntegrationClick?.(integrationId);
      return;
    }
    try {
      await connectIntegration(integrationId);
    } catch (error) {
      console.error("Failed to connect integration:", error);
    }
  };

  return { ...catalog, isPending, handleConnect };
}
