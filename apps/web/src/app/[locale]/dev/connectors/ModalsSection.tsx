"use client";

import type { MyIntegrationItem } from "@shared/api/generated";
import { connectedAsLabel } from "@shared/settings";
import { useState } from "react";
import {
  AWS_CLI,
  GITHUB_CLI,
  RESEND,
} from "@/app/[locale]/dev/connectors/fixtures";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { BearerTokenModal } from "@/features/integrations/components/BearerTokenModal";
import { MCPIntegrationModal } from "@/features/integrations/components/MCPIntegrationModal";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { toast } from "@/lib/toast";
import { GalleryCell, GallerySection } from "./GalleryCell";

/** The key modal as KeyConnectModal wires it, one per cell. */
function KeyModalLauncher({ integration }: { integration: MyIntegrationItem }) {
  const { connectIntegrationWithoutToast } = useIntegrations();
  const [isOpen, setIsOpen] = useState(false);
  return (
    <>
      <GaiaButton variant="default-soft" onPress={() => setIsOpen(true)}>
        Connect {integration.name}
      </GaiaButton>
      <BearerTokenModal
        isOpen={isOpen}
        onClose={() => setIsOpen(false)}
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
    </>
  );
}

const MODAL_CONNECTORS = [
  { state: "one key (Resend)", integration: RESEND },
  { state: "sign in or a key (GitHub CLI)", integration: GITHUB_CLI },
  { state: "three fields (AWS CLI)", integration: AWS_CLI },
];

function McpModalLauncher() {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <>
      <GaiaButton variant="default-soft" onPress={() => setIsOpen(true)}>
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
        {MODAL_CONNECTORS.map(({ state, integration }) => (
          <GalleryCell
            key={integration.id}
            component="BearerTokenModal"
            state={state}
            integrations={[integration]}
          >
            <KeyModalLauncher integration={integration} />
          </GalleryCell>
        ))}
        <GalleryCell component="MCPIntegrationModal" state="add MCP server">
          <McpModalLauncher />
        </GalleryCell>
      </div>
    </GallerySection>
  );
}
