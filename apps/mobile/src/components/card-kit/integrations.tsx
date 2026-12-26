import type {
  ConnectIntegrationRequest,
  SuggestedIntegrationCard,
} from "@gaia/shared/api/generated";
import { useRouter } from "expo-router";
import { useState } from "react";
import { toast } from "sonner-native";
import {
  NEEDS_KEY,
  useIntegrations,
} from "@/features/integrations/hooks/useIntegrations";
import { Chip } from "./chip";

/** Where one of the user's integrations, and the community's, are shown in full. */
export function useIntegrationPages() {
  const router = useRouter();
  return {
    openIntegration: (id: string) =>
      router.push({ pathname: "/integrations", params: { id } }),
    openMarketplace: (slug?: string) =>
      router.push({
        pathname: "/integrations/community",
        params: slug ? { slug } : {},
      }),
  };
}

/** Connect an integration for a card that shows the progress and outcome itself. */
export function useConnectIntegration() {
  const { connectIntegration } = useIntegrations();
  return (
    id: string,
    { connector_fields, account_id }: Partial<ConnectIntegrationRequest>,
  ) =>
    connectIntegration(id, {
      connectorFields: connector_fields ?? undefined,
      accountId: account_id ?? undefined,
    });
}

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
      const { status, error } = await addIntegration(id);
      if (status === "connected") toast.success(`${name} connected`);
      // Its page has the field for the key.
      else if (error === NEEDS_KEY) openMarketplace(slug);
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
