"use client";

import { Kbd, ScrollShadow, Tooltip } from "@heroui/react";
import { InternetIcon, PuzzleIcon } from "@icons";
import type { MyIntegrationItem } from "@shared/api/generated";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { integrationPagePath } from "@/features/integrations/constants/connect";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { useIntegrationModalActions } from "@/stores/uiStore";

/** The left nav's integration list; each item opens the page's sidebar through its link, so the page owns the one panel. */
export default function IntegrationsSidebar() {
  const { openIntegrationModal } = useIntegrationModalActions();
  const { integrations } = useIntegrations();

  const renderIntegrationItem = (integration: MyIntegrationItem) => {
    const isConnected = integration.status === "connected";
    const isCreated = integration.status === "created";
    const isPublic = integration.isPublic === true;

    return (
      <LinkButton
        key={integration.id}
        href={integrationPagePath(integration.id)}
        scroll={false}
        fullWidth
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
            {isCreated && (
              <span className="h-1.5 w-1.5 rounded-full bg-warning" />
            )}
          </div>
        </div>
      </LinkButton>
    );
  };

  return (
    <div className="flex flex-col space-y-3">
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
