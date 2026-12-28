"use client";

import { connectedAsLabel } from "@shared/settings";
import { BearerTokenModal } from "@/features/integrations/components/BearerTokenModal";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { toast } from "@/lib/toast";
import { useKeyConnectStore } from "@/stores/keyConnectStore";

/** The signed-in app's key and sign-in modal, mounted once and opened through its store. */
export function KeyConnectModal() {
  const { isOpen, integration, close } = useKeyConnectStore();
  const { connectIntegrationWithoutToast } = useIntegrations();
  if (!integration) return null;
  return (
    <BearerTokenModal
      isOpen={isOpen}
      onClose={close}
      integration={integration}
      connect={connectIntegrationWithoutToast}
      onConnected={(accountLabel) => {
        toast.success(
          accountLabel
            ? connectedAsLabel(accountLabel)
            : `Connected to ${integration.name}`,
        );
      }}
    />
  );
}
