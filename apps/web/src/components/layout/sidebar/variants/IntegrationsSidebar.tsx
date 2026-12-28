"use client";

import { Kbd, ScrollShadow, Tooltip } from "@heroui/react";
import { InternetIcon, PuzzleIcon, Search01Icon } from "@icons";
import type { MyIntegrationItem } from "@shared/api/generated";
import { isInUse } from "@shared/integrations";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { TruncatedText } from "@/components/shared/TruncatedText";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import {
  APP_MARKETPLACE_PATH,
  integrationPagePath,
} from "@/features/integrations/constants/connect";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { useIntegrationModalActions } from "@/stores/uiStore";

function renderIntegrationItem(integration: MyIntegrationItem) {
  const isConnected = integration.status === "connected";
  const isPending = integration.connectionState === "pending";
  const isPublic = integration.isPublic === true;

  return (
    <LinkButton
      key={integration.id}
      href={integrationPagePath(integration.id)}
      scroll={false}
      fullWidth
      className="justify-start text-start text-sm"
      variant="nav"
      tone="faint"
      hoverTone="body"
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
        <TruncatedText>{integration.name}</TruncatedText>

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
    </LinkButton>
  );
}

/** The left nav's list of the user's own integrations; each item opens the page's sidebar through its link, so the page owns the one panel. */
export default function IntegrationsSidebar() {
  const { openIntegrationModal } = useIntegrationModalActions();
  const { integrations } = useIntegrations();
  const mine = integrations.filter(isInUse);

  return (
    <div className="flex flex-col space-y-3">
      <Tooltip>
        <GaiaButton
          variant="nav-accent"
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
            <Kbd className="text-3xs">C</Kbd>
          </span>
        </Tooltip.Content>
      </Tooltip>

      <LinkButton
        href={APP_MARKETPLACE_PATH}
        fullWidth
        className="justify-start text-sm"
        variant="nav"
        size="sm"
      >
        <Search01Icon className="h-4 w-4" />
        Browse marketplace
      </LinkButton>

      {mine.length > 0 && (
        <div className="space-y-1">
          <ScrollShadow className="max-h-[calc(100vh-27rem)]" hideScrollBar>
            <div className="space-y-0.5">
              {mine.map((integration) => renderIntegrationItem(integration))}
            </div>
          </ScrollShadow>
        </div>
      )}
    </div>
  );
}
