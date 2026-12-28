import type { SuggestedIntegrationCard } from "@shared/api/generated";
import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useCallback, useState } from "react";
import { integrationsApi } from "@/features/integrations/api/integrationsApi";
import {
  integrationKeys,
  invalidateIntegrationCaches,
} from "@/features/integrations/api/queryKeys";
import {
  finishInBrowserMessage,
  integrationPagePath,
} from "@/features/integrations/constants/connect";
import { useIsSigningIn } from "@/features/integrations/hooks/useCliLogin";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { usePrimaryAccountName } from "@/features/integrations/hooks/usePrimaryAccountName";
import { MARKETPLACE_PATH } from "@/features/integrations/lib/marketplaceDirectoryPages";
import { marketplacePath } from "@/features/integrations/lib/marketplaceSlug";
import { toast } from "@/lib/toast";

export { InstanceSetupNotice } from "@/features/integrations/components/InstanceSetupNotice";
export { useIntegrations };

/** Connect an integration for a card that shows the progress and outcome itself, so no toast. */
export const useConnectIntegration = () =>
  useIntegrations().connectIntegrationWithoutToast;

/** Read the user's integrations again; settles once the new list is in. */
export function useRefreshIntegrations() {
  const queryClient = useQueryClient();
  return useCallback(
    () => queryClient.invalidateQueries({ queryKey: integrationKeys.all }),
    [queryClient],
  );
}

/** A connector's sign-in under way, and the account it is stored as when asked to read it. */
export function useConnectorAccount(id: string, readsAccount: boolean) {
  const isSigningIn = useIsSigningIn(id);
  const { name } = usePrimaryAccountName(id, readsAccount);
  return { isSigningIn, storedAccount: name };
}

/** Where one of the user's integrations, and the community's, are shown in full. */
export function useIntegrationPages() {
  const router = useRouter();
  return {
    openIntegration: (id: string) => router.push(integrationPagePath(id)),
    openMarketplace: (slug?: string) =>
      router.push(
        slug ? marketplacePath(encodeURIComponent(slug)) : MARKETPLACE_PATH,
      ),
  };
}

/** Add a community integration to the user's account, following its OAuth redirect when it needs one. */
export function useAddCommunityIntegration(
  suggestion: SuggestedIntegrationCard,
) {
  const queryClient = useQueryClient();
  const { openMarketplace } = useIntegrationPages();
  const [isAdding, setIsAdding] = useState(false);

  const add = async () => {
    setIsAdding(true);
    const toastId = toast.loading(`Adding ${suggestion.name}...`);
    try {
      const result = await integrationsApi.addIntegration(suggestion.id);
      if (result.status === "connected") {
        toast.success(`${suggestion.name} connected successfully`, {
          id: toastId,
        });
        invalidateIntegrationCaches(queryClient);
      } else if (result.status === "redirecting") {
        toast.dismiss(toastId);
      } else if (result.status === "opened") {
        toast.info(finishInBrowserMessage(suggestion.name), { id: toastId });
      } else if (result.status === "bearer_required") {
        // Its own page takes the key.
        toast.dismiss(toastId);
        openMarketplace(suggestion.slug);
      } else {
        toast.error(`Failed to connect ${suggestion.name}`, { id: toastId });
      }
    } catch (error) {
      toast.error(
        `Error: ${error instanceof Error ? error.message : "Unknown error"}`,
        { id: toastId },
      );
    } finally {
      setIsAdding(false);
    }
  };

  return { isAdding, add };
}
