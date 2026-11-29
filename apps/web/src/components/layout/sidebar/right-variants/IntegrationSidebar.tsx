"use client";

import { Chip, Skeleton } from "@heroui/react";
import type { MyIntegrationItem } from "@shared/api/generated";
import nextDynamic from "next/dynamic";
import { useState } from "react";
import { chipVariants } from "@/components/shared/controlVariants";
import { shapeVariants } from "@/components/shared/shape";
import { toneVariants } from "@/components/shared/tone";
import { SidebarContent, SidebarHeader } from "@/components/ui/sidebar";
import { InstanceSetupCallout } from "@/features/integrations/components/InstanceSetupNotice";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { IntegrationPermissionsModal } from "@/features/integrations/components/IntegrationPermissionsModal";
import { IntegrationRelatedWorkflows } from "@/features/integrations/components/IntegrationRelatedWorkflows";
import { NoLongerPublishedNote } from "@/features/integrations/components/NoLongerPublishedNote";
import { useIntegrationOwnership } from "@/features/integrations/hooks/useIntegrationOwnership";
import { useIntegrationPermissions } from "@/features/integrations/hooks/useIntegrationPermissions";
import { useIntegrationTools } from "@/features/integrations/hooks/useIntegrationTools";
import type {
  ConnectIntegrationOutcome,
  IntegrationConnectOptions,
} from "@/features/integrations/types";
import { isSettingUpTools } from "@/features/integrations/utils/catalog";
import { ConnectorDetails } from "./integration-sidebar/ConnectorDetails";
import { ConnectorToolList } from "./integration-sidebar/ConnectorToolList";
import { IntegrationAccounts } from "./integration-sidebar/IntegrationAccounts";
import { IntegrationActions } from "./integration-sidebar/IntegrationActions";
import { IntegrationHeaderChips } from "./integration-sidebar/IntegrationHeaderChips";
import { IntegrationToolsHeading } from "./integration-sidebar/IntegrationToolsHeading";

// Only needed when the instructions modal opens; keeps KaTeX/Streamdown CSS
// out of the app shell's blocking stylesheets.
const IntegrationInstructionsEditor = nextDynamic(
  () =>
    import(
      "@/features/integrations/components/IntegrationInstructionsEditor"
    ).then((mod) => ({ default: mod.IntegrationInstructionsEditor })),
  { ssr: false },
);

// Placeholder chip widths shown while an integration's tools load (on-demand
// fetch or post-connect discovery). Distinct values double as React keys.
const TOOL_SKELETON_WIDTHS = ["w-24", "w-20", "w-28", "w-16", "w-32", "w-14"];

interface IntegrationSidebarProps {
  integration: MyIntegrationItem;
  onConnect: (
    integrationId: string,
    options?: IntegrationConnectOptions,
  ) => Promise<ConnectIntegrationOutcome>;
  onDisconnect?: (integrationId: string) => void;
  onDelete?: (integrationId: string) => Promise<void>;
  onPublish?: (integrationId: string) => Promise<void>;
  onUnpublish?: (integrationId: string) => Promise<void>;
  category?: string;
}

export const IntegrationSidebar: React.FC<IntegrationSidebarProps> = ({
  integration,
  onConnect,
  onDisconnect,
  onDelete,
  onPublish,
  onUnpublish,
  category,
}) => {
  const isConnected = integration.status === "connected";
  // Composio integrations hold several accounts; an expired one still lists
  // its accounts so each can be reconnected or removed.
  const hasAccounts =
    integration.managedBy === "composio" &&
    (isConnected || integration.status === "expired");
  const {
    tools: integrationTools,
    mentionNames: toolMentionNames,
    connectorTools,
    isLoading: isLoadingTools,
  } = useIntegrationTools(integration, category);
  const { isOwnIntegration, isForkedIntegration } =
    useIntegrationOwnership(integration);
  // The sidebar only reads its approval state — configuring it lives in the
  // modal behind the Permissions button.
  const permissions = useIntegrationPermissions(integrationTools);
  const [permissionsOpen, setPermissionsOpen] = useState(false);

  // Show the tool skeleton both on the initial on-demand fetch and while the
  // server says a just-connected integration is still discovering its tools —
  // either way the list is empty and would otherwise flash in.
  const isSettling = isSettingUpTools(integration);
  const toolCount = integration.connector
    ? connectorTools.length
    : integrationTools.length;
  const showToolsSkeleton = toolCount === 0 && (isLoadingTools || isSettling);

  return (
    <div className="flex h-full max-h-[calc(100vh-60px)] flex-col px-5">
      <SidebarHeader>
        <div className="w-fit">
          <IntegrationIcon
            integrationId={integration.id}
            iconUrl={integration.iconUrl}
            category={integration.category}
            size={40}
          />
        </div>
        <div className="mb-0 mt-2 flex flex-col items-start gap-1">
          <IntegrationHeaderChips
            integration={integration}
            isOwnIntegration={isOwnIntegration}
            isForkedIntegration={isForkedIntegration}
          />

          <h1 className="text-2xl font-semibold text-zinc-100">
            {integration.name}
          </h1>

          <p className="text-sm leading-relaxed font-light text-zinc-400">
            {integration.description}
          </p>
          <NoLongerPublishedNote integration={integration} />
          {integration.origin === "instance" && (
            <p className="rounded-2xl bg-zinc-800 p-3 text-xs text-zinc-400">
              Added from the Composio catalog by this instance&apos;s admin.
              GAIA can use all of its tools, but it has no triggers, so
              workflows cannot start from its events.
            </p>
          )}
        </div>

        {integration.instanceSetupRequired && !isConnected ? (
          <InstanceSetupCallout name={integration.name} />
        ) : (
          <IntegrationActions
            integration={integration}
            isConnected={isConnected}
            onConnect={onConnect}
            onDisconnect={onDisconnect}
            onDelete={onDelete}
            onPublish={onPublish}
            onUnpublish={onUnpublish}
          />
        )}

        {integration.connector && (
          <ConnectorDetails
            integrationId={integration.id}
            connector={integration.connector}
            isConnected={isConnected}
          />
        )}

        {hasAccounts && (
          <IntegrationAccounts
            integration={integration}
            onConnect={onConnect}
          />
        )}

        {isConnected && (
          <div className="mt-3">
            <IntegrationInstructionsEditor
              integration={integration}
              toolNames={toolMentionNames}
            />
          </div>
        )}
        <IntegrationToolsHeading
          toolCount={toolCount}
          isConnected={isConnected && !integration.connector}
          showToolsSkeleton={showToolsSkeleton}
          isSettling={isSettling}
          setupFailed={integration.toolsSetup === "failed"}
          onOpenPermissions={() => setPermissionsOpen(true)}
        />
      </SidebarHeader>

      <SidebarContent className="flex-1 min-h-0 flex flex-col overflow-hidden">
        {connectorTools.length > 0 && (
          <div className="flex-1 min-h-0 overflow-y-auto pb-2">
            <ConnectorToolList
              integrationId={integration.id}
              tools={connectorTools}
            />
          </div>
        )}
        {integrationTools.length > 0 && (
          <div className="flex-1 min-h-0 overflow-y-auto pb-2">
            <div className="flex flex-wrap gap-2 content-start">
              {integrationTools.map((tool) => (
                <Chip
                  key={tool.name}
                  variant="tertiary"
                  color="default"
                  className={shapeVariants({
                    shape: "pill",
                    className: chipVariants({
                      isBordered: true,
                      className: toneVariants({
                        tone: "dim",
                        className: "font-light",
                      }),
                    }),
                  })}
                >
                  {tool.label}
                </Chip>
              ))}
            </div>
          </div>
        )}
        {showToolsSkeleton && (
          <div className="flex-1 min-h-0 overflow-y-auto pb-2">
            <div className="flex flex-wrap gap-2 content-start">
              {TOOL_SKELETON_WIDTHS.map((width) => (
                <Skeleton key={width} className={`h-7 ${width} rounded-full`} />
              ))}
            </div>
          </div>
        )}

        <div className="shrink-0 pb-4">
          <IntegrationRelatedWorkflows integrationId={integration.id} />
        </div>
      </SidebarContent>

      {isConnected && (
        <IntegrationPermissionsModal
          name={integration.name}
          tools={integrationTools}
          permissions={permissions}
          isOpen={permissionsOpen}
          onOpenChange={setPermissionsOpen}
        />
      )}
    </div>
  );
};
