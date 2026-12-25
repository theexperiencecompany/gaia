"use client";

import type { MyIntegrationItem } from "@shared/api/generated";
import {
  draftedConnector,
  GITHUB_CLI,
  RESEND,
  STRIPE_SDK,
  withdrawnConnector,
  withStatus,
} from "@/app/[locale]/dev/connectors/fixtures";
import { IntegrationSidebar } from "@/components/layout/sidebar/right-variants/IntegrationSidebar";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { GalleryCell, GallerySection } from "./GalleryCell";

/** The sidebar wired to the cell's own integrations hook, as the integrations page wires it. */
function WiredSidebar({ integration }: { integration: MyIntegrationItem }) {
  const { connectIntegration, disconnectIntegration, deleteCustomIntegration } =
    useIntegrations();
  return (
    <div className="h-[640px] w-[380px] overflow-hidden rounded-2xl bg-secondary-bg pt-4">
      <IntegrationSidebar
        integration={integration}
        onConnect={connectIntegration}
        onDisconnect={disconnectIntegration}
        onDelete={deleteCustomIntegration}
        category={integration.category}
      />
    </div>
  );
}

export function SidebarSection({ ownerId }: { ownerId: string | null }) {
  const drafted = draftedConnector(ownerId);
  const states: { state: string; integration: MyIntegrationItem }[] = [
    { state: "Resend: not connected", integration: RESEND },
    {
      state: "Resend: connected with account",
      integration: withStatus(RESEND, "connected"),
    },
    {
      state: "Resend: disconnected (expired)",
      integration: withStatus(RESEND, "expired"),
    },
    {
      state: "GitHub CLI: connected",
      integration: withStatus(GITHUB_CLI, "connected"),
    },
    { state: "Stripe SDK: not connected", integration: STRIPE_SDK },
    {
      state: "Stripe SDK: connected",
      integration: withStatus(STRIPE_SDK, "connected"),
    },
    { state: "drafted: not connected", integration: drafted },
    {
      state: "drafted: connected",
      integration: withStatus(drafted, "connected"),
    },
    {
      state: "no longer published: connected",
      integration: withdrawnConnector("connected"),
    },
  ];
  return (
    <GallerySection
      id="sidebar"
      title="Right sidebar detail"
      note="IntegrationSidebar renders ConnectorDetails, IntegrationActions and Not/ConnectedActions. Connect opens the real key modal."
    >
      <div className="flex flex-wrap gap-6">
        {states.map(({ state, integration }) => (
          <GalleryCell
            key={state}
            component="IntegrationSidebar"
            state={state}
            integrations={[integration]}
          >
            <WiredSidebar integration={integration} />
          </GalleryCell>
        ))}
      </div>
    </GallerySection>
  );
}
