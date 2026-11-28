"use client";

import { Kbd, ScrollShadow, Tooltip } from "@heroui/react";
import { InternetIcon, PuzzleIcon } from "@icons";
import type { MyIntegrationItem } from "@shared/api/generated";
import { integrationConnectionState } from "@shared/utils";
import { useCallback, useMemo, useState } from "react";
import RightSidebarPanel from "@/components/layout/sidebar/RightSidebarPanel";
import { IntegrationSidebar } from "@/components/layout/sidebar/right-variants/IntegrationSidebar";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { useIntegrationModalActions } from "@/stores/uiStore";

export default function IntegrationsSidebar() {
  const { openIntegrationModal } = useIntegrationModalActions();
  const {
    integrations,
    connectIntegration,
    disconnectIntegration,
    deleteCustomIntegration,
    publishIntegration,
    unpublishIntegration,
  } = useIntegrations();

  // Track which integration is currently shown in the right sidebar
  const [selectedIntegrationId, setSelectedIntegrationId] = useState<
    string | null
  >(null);

  const clearSelection = useCallback(() => setSelectedIntegrationId(null), []);

  const selectedIntegration = useMemo(
    () => integrations.find((i) => i.id === selectedIntegrationId) ?? null,
    [integrations, selectedIntegrationId],
  );

  const handleDisconnect = useCallback(
    async (id: string) => {
      await disconnectIntegration(id);
      setSelectedIntegrationId(null);
    },
    [disconnectIntegration],
  );

  const handleDelete = useCallback(
    async (id: string) => {
      await deleteCustomIntegration(id);
      setSelectedIntegrationId(null);
    },
    [deleteCustomIntegration],
  );

  const handleIntegrationClick = useCallback(
    (integration: MyIntegrationItem) => {
      setSelectedIntegrationId(integration.id);
    },
    [],
  );

  const renderIntegrationItem = useCallback(
    (integration: MyIntegrationItem) => {
      const isConnected = integration.status === "connected";
      const isPending =
        integrationConnectionState(
          integration.status,
          integration.managedBy,
        ) === "pending";
      const isPublic = integration.isPublic === true;

      return (
        <GaiaButton
          key={integration.id}
          fullWidth
          onPress={() => handleIntegrationClick(integration)}
          className="justify-start text-start text-sm"
          variant="ghost"
          tone="faint"
          hoverTone="dim"
          inset="tight"
          size="sm"
        >
          <div className="relative">
            <IntegrationIcon
              integrationId={integration.id}
              iconUrl={integration.iconUrl}
              size={18}
            />
          </div>
          <div className="flex items-center justify-between w-full">
            <span className="truncate">{integration.name}</span>

            <div className="flex items-center gap-2">
              {isPublic && (
                <InternetIcon width={14} height={14} className="text-accent" />
              )}
              {isConnected && (
                <span className="h-1.5 w-1.5 rounded-full bg-success" />
              )}
              {isPending && (
                <span className="h-1.5 w-1.5 rounded-full bg-warning" />
              )}
            </div>
          </div>
        </GaiaButton>
      );
    },
    [handleIntegrationClick],
  );

  const isCustomIntegration = selectedIntegration?.source === "custom";

  return (
    <div className="flex flex-col space-y-3">
      {selectedIntegration && (
        <RightSidebarPanel mode="sidebar" onClose={clearSelection}>
          <IntegrationSidebar
            integration={selectedIntegration}
            onConnect={connectIntegration}
            onDisconnect={handleDisconnect}
            onDelete={isCustomIntegration ? handleDelete : undefined}
            onPublish={isCustomIntegration ? publishIntegration : undefined}
            onUnpublish={isCustomIntegration ? unpublishIntegration : undefined}
            category={selectedIntegration.name}
          />
        </RightSidebarPanel>
      )}
      <Tooltip>
        <GaiaButton
          variant="accent-soft"
          tone="accent"
          className="w-full justify-start text-sm"
          size="sm"
          onPress={openIntegrationModal}
          data-keyboard-shortcut="create-integration"
        >
          <PuzzleIcon className="h-4 w-4 outline-0" />
          Create Integration
        </GaiaButton>
        <Tooltip.Content placement="right">
          <span className="flex items-center gap-2">
            Create Integration
            <Kbd className="text-[10px]">C</Kbd>
          </span>
        </Tooltip.Content>
      </Tooltip>

      {integrations.length > 0 && (
        <div className="space-y-1">
          <ScrollShadow className="max-h-[calc(100vh-27rem)]" hideScrollBar>
            <div className="space-y-0.5">
              {integrations.map((integration) =>
                renderIntegrationItem(integration),
              )}
            </div>
          </ScrollShadow>
        </div>
      )}
    </div>
  );
}
