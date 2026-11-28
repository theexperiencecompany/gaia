"use client";

import { useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { BearerTokenModal } from "@/features/integrations/components/BearerTokenModal";
import { MCPIntegrationModal } from "@/features/integrations/components/MCPIntegrationModal";
import { useBearerTokenModal } from "@/features/integrations/hooks/useBearerTokenModal";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { toast } from "@/lib/toast";
import { connectedAsLabel } from "@/utils/connectedAsLabel";

import { RESEND } from "./fixtures";
import { GalleryCell, GallerySection } from "./GalleryCell";

/** The key modal wired as IntegrationActions wires it. */
function KeyModalLauncher() {
  const { connectIntegrationWithoutToast } = useIntegrations();
  const bearer = useBearerTokenModal({
    connect: (id, token) =>
      connectIntegrationWithoutToast(id, { bearerToken: token }),
    onConnected: (_id, result) => {
      toast.success(
        "accountLabel" in result && result.accountLabel
          ? connectedAsLabel(result.accountLabel)
          : `Connected to ${RESEND.name}`,
      );
    },
  });
  return (
    <>
      <GaiaButton variant="secondary" onPress={() => bearer.open(RESEND)}>
        Open the Resend key modal
      </GaiaButton>
      <BearerTokenModal
        isOpen={bearer.isOpen}
        onClose={bearer.close}
        integrationId={bearer.integrationId}
        integrationName={bearer.integrationName}
        connector={bearer.connector}
        onSubmit={bearer.submit}
      />
    </>
  );
}

function McpModalLauncher() {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <>
      <GaiaButton variant="secondary" onPress={() => setIsOpen(true)}>
        Open the MCP server modal
      </GaiaButton>
      <MCPIntegrationModal isOpen={isOpen} onClose={() => setIsOpen(false)} />
    </>
  );
}

export function ModalsSection() {
  return (
    <GallerySection
      id="modals"
      title="Modals"
      note="Keys with 'pending' never answer and keys with 'revoked' are refused. Creating an MCP server is refused by the gallery transport."
    >
      <div className="flex flex-wrap gap-6">
        <GalleryCell
          component="BearerTokenModal"
          state="Resend key"
          integrations={[RESEND]}
        >
          <KeyModalLauncher />
        </GalleryCell>
        <GalleryCell component="MCPIntegrationModal" state="add MCP server">
          <McpModalLauncher />
        </GalleryCell>
      </div>
    </GallerySection>
  );
}
