import type { SuggestedIntegrationCard } from "@gaia/shared/api/generated";
import { useState } from "react";
import { Linking } from "react-native";
import { toast } from "sonner-native";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { webUrl } from "@/lib/constants";
import { Chip } from "./chip";

const openWeb = (path: string) => void Linking.openURL(webUrl(path));

/** The phone has no integration screens yet, so these open on the web. */
export function useIntegrationPages() {
  return {
    openIntegration: (id: string) =>
      openWeb(`/integrations?id=${encodeURIComponent(id)}`),
    openMarketplace: (slug?: string) =>
      openWeb(
        slug
          ? `/marketplace/${encodeURIComponent(slug.replaceAll("_", "-"))}`
          : "/marketplace",
      ),
  };
}

/** Connect an integration for a card that shows the progress and outcome itself. */
export const useConnectIntegration = () => useIntegrations().connectIntegration;

/** Read the user's integrations again. */
export const useRefreshIntegrations = () => useIntegrations().refetch;

/** The phone sends a CLI sign-in to the web and shows no account names. */
export const useConnectorAccount = (_id: string, _readsAccount: boolean) => ({
  isSigningIn: false,
  storedAccount: null,
});

/** Add a community integration to the user's account, through its sign-in when it needs one. */
export function useAddCommunityIntegration({
  id,
  name,
  slug,
}: SuggestedIntegrationCard) {
  const { addIntegration } = useIntegrations();
  const { openMarketplace } = useIntegrationPages();
  const [isAdding, setIsAdding] = useState(false);
  const add = async () => {
    setIsAdding(true);
    try {
      const { status, needsKey } = await addIntegration(id);
      // Its own page takes the key.
      if (needsKey) openMarketplace(slug);
      else if (status === "connected") toast.success(`${name} connected`);
      else if (status !== "dismissed") toast.error(`Couldn't connect ${name}`);
    } catch {
      toast.error(`Couldn't add ${name}, please try again`);
    }
    setIsAdding(false);
  };
  return { isAdding, add };
}

/** Stands in for Connect on an integration this server has no setup for. */
export function InstanceSetupNotice() {
  return (
    <Chip size="sm">
      <Chip.Label>Not set up here</Chip.Label>
    </Chip>
  );
}
