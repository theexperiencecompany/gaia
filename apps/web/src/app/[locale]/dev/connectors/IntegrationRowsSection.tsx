"use client";

import type { MyIntegrationItem } from "@shared/api/generated";
import { IntegrationSection } from "@/features/integrations/components/IntegrationSection";
import { IntegrationsCard } from "@/features/integrations/components/IntegrationsCard";
import { toast } from "@/lib/toast";

import {
  draftedConnector,
  GITHUB_CLI,
  RESEND,
  STRIPE_SDK,
  withStatus,
} from "./fixtures";
import { GalleryCell, GallerySection } from "./GalleryCell";

const announceConnect = (id: string) => toast.info(`Connect pressed for ${id}`);

export function IntegrationRowsSection({
  ownerId,
}: {
  ownerId: string | null;
}) {
  const drafted = draftedConnector(ownerId);
  const notYetConnected: MyIntegrationItem[] = [
    GITHUB_CLI,
    RESEND,
    STRIPE_SDK,
    drafted,
  ];
  const connected: MyIntegrationItem[] = [
    withStatus(GITHUB_CLI, "connected"),
    withStatus(RESEND, "connected"),
    withStatus(STRIPE_SDK, "connected"),
    withStatus(drafted, "connected"),
  ];
  const disconnected: MyIntegrationItem[] = [
    withStatus(GITHUB_CLI, "expired"),
    withStatus(RESEND, "expired"),
    withStatus(STRIPE_SDK, "expired"),
    withStatus(drafted, "expired"),
  ];
  return (
    <GallerySection
      id="rows"
      title="Integrations page rows"
      note="Each list holds a catalog CLI, REST and SDK connector and one the agent drafted."
    >
      <GalleryCell
        component="IntegrationSection"
        state="not connected / drafted"
      >
        <IntegrationSection
          title="Developer"
          integrations={notYetConnected}
          onConnect={announceConnect}
        />
      </GalleryCell>
      <GalleryCell component="IntegrationSection" state="connected">
        <IntegrationSection
          title="Connected"
          chipColor="primary"
          integrations={connected}
          onConnect={announceConnect}
        />
      </GalleryCell>
      <GalleryCell
        component="IntegrationSection"
        state="disconnected (expired)"
      >
        <IntegrationSection
          title="Needs attention"
          integrations={disconnected}
          onConnect={announceConnect}
        />
      </GalleryCell>
      <GalleryCell
        component="IntegrationsCard"
        state="sidebar card, mixed"
        integrations={[
          withStatus(GITHUB_CLI, "connected"),
          withStatus(RESEND, "expired"),
          drafted,
          STRIPE_SDK,
        ]}
      >
        <div className="max-w-sm">
          <IntegrationsCard />
        </div>
      </GalleryCell>
    </GallerySection>
  );
}
