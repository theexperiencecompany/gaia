import { useIntegrationCatalog } from "@shared/integrations";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { useIntegrations } from "./useIntegrations";

interface UseIntegrationsListParams {
  searchQuery: string;
  selectedCategory: string;
}

export function useIntegrationsList({
  searchQuery,
  selectedCategory,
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
    try {
      await connectIntegration(integrationId);
    } catch (error) {
      console.error("Failed to connect integration:", error);
    }
  };

  return { ...catalog, isPending, handleConnect };
}
