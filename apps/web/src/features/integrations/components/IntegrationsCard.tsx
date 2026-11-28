import type { Key } from "@heroui/react";
import { Accordion, Tooltip } from "@heroui/react";
import { Add01Icon, ConnectIcon, RedoIcon } from "@icons";
import type { MyIntegrationItem } from "@shared/api/generated";
import {
  CONNECT_ACTION_LABEL,
  INTEGRATION_STATE_ORDER,
  integrationConnectionState,
} from "@shared/utils";
import type React from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { InstanceSetupNotice } from "@/features/integrations/components/InstanceSetupNotice";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { useRouter } from "@/i18n/navigation";
import { useIntegrationsAccordion } from "@/stores/uiStore";

const ITEM_SIZE_CLASSES = {
  small: "gap-2 rounded-xl p-2",
  default: "gap-3 rounded-2xl p-4",
} as const;

interface IntegrationsCardProps {
  onClose?: () => void;
  onIntegrationClick?: (integrationId: string) => void;
  size?: "default" | "small";
}

const IntegrationItem: React.FC<{
  integration: MyIntegrationItem;
  onConnect: (id: string) => void;
  onClick: (id: string) => void;
  size: keyof typeof ITEM_SIZE_CLASSES;
}> = ({ integration, onConnect, onClick, size }) => {
  const state = integrationConnectionState(
    integration.status,
    integration.managedBy,
  );
  const isConnected = state === "connected";
  // Custom integrations are always available, platform integrations use available field
  const isAvailable = integration.source === "custom" || integration.available;
  // Pending or expired grants need user action — same treatment as the rows
  // on the integrations page (IntegrationsList): amber retry/reconnect affordance.
  const needsAttention = state === "pending" || state === "expired";
  const actionLabel = CONNECT_ACTION_LABEL[state];

  const handleClick = () => {
    onClick(integration.id);
  };

  const handleConnectClick = () => {
    onConnect(integration.id);
  };

  return (
    <div
      className={`flex min-h-12 items-center overflow-hidden ${ITEM_SIZE_CLASSES[size]} bg-zinc-800/40 transition hover:bg-zinc-700`}
    >
      <button
        type="button"
        className="flex min-w-0 flex-1 cursor-pointer items-center gap-3 text-left"
        onClick={handleClick}
      >
        <div className="shrink-0">
          <IntegrationIcon
            integrationId={integration.id}
            iconUrl={integration.iconUrl}
            category={integration.category}
            size={26}
          />
        </div>

        {size !== "small" ? (
          <div className="flex min-w-0 flex-1 flex-col gap-1">
            <div className="text-sm font-medium">{integration.name}</div>
            <div className="truncate text-xs font-light text-zinc-400">
              {integration.description}
            </div>
          </div>
        ) : (
          <div className="min-w-0 flex-1 truncate text-left text-sm font-medium">
            {integration.name}
          </div>
        )}
      </button>

      {/* Inline status: a colored dot when connected, otherwise the action
          button (pending reads as Retry, expired as Reconnect, never Connect). */}
      <div className="flex shrink-0 items-center">
        {isConnected ? (
          <span className="h-2 w-2 rounded-full bg-success" />
        ) : integration.instanceSetupRequired ? (
          <InstanceSetupNotice />
        ) : (
          (isAvailable || needsAttention) &&
          (size === "small" ? (
            // A small tile keeps its width for the name; the action is an icon.
            <Tooltip>
              <GaiaButton
                size="sm"
                variant="secondary"
                isIconOnly
                aria-label={actionLabel}
                onPress={handleConnectClick}
              >
                {needsAttention ? (
                  <RedoIcon width={16} height={16} />
                ) : (
                  <ConnectIcon width={16} height={16} />
                )}
              </GaiaButton>
              <Tooltip.Content>{actionLabel}</Tooltip.Content>
            </Tooltip>
          ) : (
            <GaiaButton
              size="sm"
              variant="secondary"
              className="text-xs"
              onPress={handleConnectClick}
            >
              {needsAttention && <RedoIcon width={16} height={16} />}
              {actionLabel}
            </GaiaButton>
          ))
        )}
      </div>
    </div>
  );
};

export const IntegrationsCard: React.FC<IntegrationsCardProps> = ({
  onClose,
  onIntegrationClick,
  size = "default",
}) => {
  const { integrations, connectIntegration } = useIntegrations();

  const { isExpanded, setExpanded } = useIntegrationsAccordion();
  const router = useRouter();

  // Only the user's own integrations: connected, added but not connected yet
  // (a drafted connector included) or expired. The full catalog lives on the
  // integrations page.
  const myIntegrations = integrations.filter(
    (i) => i.status !== "not_connected",
  );

  // Accordion expansion state, derived from the shared store
  const expandedKeys = isExpanded ? new Set(["integrations"]) : new Set([]);

  // Handle accordion state changes
  const handleSelectionChange = (keys: Set<Key>) => {
    setExpanded(keys.has("integrations"));
  };

  const handleConnect = async (integrationId: string) => {
    try {
      await connectIntegration(integrationId);
      onClose?.();
    } catch (error) {
      console.error("Failed to connect integration:", error);
    }
  };

  const connectedCount = integrations.filter(
    (i) => i.status === "connected",
  ).length;

  return (
    <div className="mx-2 mb-3 border-b-1 border-zinc-800">
      <Accordion
        variant="default"
        expandedKeys={expandedKeys}
        onExpandedChange={handleSelectionChange}
        allowsMultipleExpanded
      >
        <Accordion.Item id="integrations">
          <Accordion.Heading>
            <Accordion.Trigger className="cursor-pointer">
              <div className="flex items-center gap-3 pt-1">
                <div className="min-w-0 flex-1">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-normal text-zinc-400">
                      Integrations
                    </span>
                    <span className="text-xs font-light text-zinc-400">
                      {connectedCount}/{myIntegrations.length}
                    </span>
                  </div>
                </div>
              </div>
              <Accordion.Indicator />
            </Accordion.Trigger>
          </Accordion.Heading>
          <Accordion.Panel>
            <div className="pb-1">
              <Accordion.Body>
                <div className="grid grid-cols-2 gap-2 pl-1">
                  {myIntegrations
                    .toSorted((a, b) => {
                      // Needs-attention first, then connected, then alphabetically
                      const aOrder =
                        INTEGRATION_STATE_ORDER[
                          integrationConnectionState(a.status, a.managedBy)
                        ];
                      const bOrder =
                        INTEGRATION_STATE_ORDER[
                          integrationConnectionState(b.status, b.managedBy)
                        ];
                      if (aOrder !== bOrder) return aOrder - bOrder;
                      return a.name.localeCompare(b.name);
                    })
                    .map((integration) => (
                      <IntegrationItem
                        key={integration.id}
                        integration={integration}
                        onConnect={handleConnect}
                        size={size}
                        onClick={(id) => onIntegrationClick?.(id)}
                      />
                    ))}
                </div>

                <GaiaButton
                  fullWidth
                  size="sm"
                  variant="default-soft"
                  tone="muted"
                  className="mt-2 text-xs"
                  onPress={() => {
                    router.push("/integrations");
                    onClose?.();
                  }}
                >
                  <Add01Icon width={15} height={15} />
                  Connect more integrations
                </GaiaButton>
              </Accordion.Body>
            </div>
          </Accordion.Panel>
        </Accordion.Item>
      </Accordion>
    </div>
  );
};
