import { Chip } from "@heroui/react";
import { RedoIcon } from "@icons";
import type { MyIntegrationItem } from "@shared/api/generated";
import { CONNECT_ACTION_LABEL, formatRelativeTime } from "@shared/utils";
import type React from "react";
import { Press } from "@/components/card-kit/press";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { TruncatedText } from "@/components/shared/TruncatedText";
import { InstanceSetupNotice } from "@/features/integrations/components/InstanceSetupNotice";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { NoLongerPublishedNote } from "@/features/integrations/components/NoLongerPublishedNote";
import {
  READ_ISSUE_CHIPS,
  SIGNED_OUT_CHIP,
} from "@/features/integrations/constants/readIssue";

const IntegrationRow: React.FC<{
  integration: MyIntegrationItem;
  onConnect: (id: string) => void;
  onClick: (id: string) => void;
}> = ({ integration, onConnect, onClick }) => {
  const state = integration.connectionState;
  const isConnected = state === "connected";
  // Custom integrations are always available, platform integrations use available field
  const isAvailable = integration.source === "custom" || integration.available;
  const needsAttention = state === "pending" || state === "expired";
  // How long the grant has been dead — the difference between "I never set this
  // up" and "this broke while I wasn't looking".
  const disconnectedAgo =
    state === "expired" && integration.expiredAt
      ? formatRelativeTime(integration.expiredAt)
      : null;
  const readIssueChip =
    isConnected && integration.readIssue
      ? READ_ISSUE_CHIPS[integration.readIssue]
      : null;
  const statusChip = state === "expired" ? SIGNED_OUT_CHIP : readIssueChip;

  const handleClick = () => {
    onClick(integration.id);
  };

  return (
    <div className="flex min-h-16 items-center gap-4 overflow-hidden rounded-2xl bg-transparent px-4 py-3 hover:bg-card-hover transition-colors duration-200">
      <Press
        className="flex min-w-0 flex-1 cursor-pointer items-center gap-4 text-left"
        onPress={handleClick}
      >
        <div className="shrink-0">
          <IntegrationIcon
            integrationId={integration.id}
            iconUrl={integration.iconUrl}
            category={integration.category}
            size={32}
          />
        </div>

        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <div className="flex min-w-0 items-center gap-2">
            <div className="truncate font-medium">{integration.name}</div>
            {statusChip && (
              <Chip size="sm" variant="soft" color="warning">
                {statusChip}
              </Chip>
            )}
          </div>
          <div className="flex min-w-0 items-center gap-2">
            {integration.noLongerPublished ? (
              <NoLongerPublishedNote integration={integration} />
            ) : (
              <div className="min-w-0 text-sm font-light text-ink-muted">
                <TruncatedText>{integration.description}</TruncatedText>
              </div>
            )}
            {disconnectedAgo && (
              <span className="shrink-0 text-xs text-ink-faint">
                Disconnected {disconnectedAgo}
              </span>
            )}
          </div>
        </div>
      </Press>

      <div className="shrink-0">
        {isConnected && (
          <Chip size="sm" variant="soft" color="success">
            Connected
          </Chip>
        )}

        {integration.instanceSetupRequired && !isConnected && (
          <InstanceSetupNotice />
        )}

        {(isAvailable || needsAttention) &&
          !isConnected &&
          !integration.instanceSetupRequired && (
            <GaiaButton
              variant={needsAttention ? "warning-soft" : "accent-soft"}
              size="sm"
              onPress={() => {
                onConnect(integration.id);
              }}
            >
              {needsAttention ? <RedoIcon width={16} height={16} /> : undefined}
              {CONNECT_ACTION_LABEL[state]}
            </GaiaButton>
          )}
      </div>
    </div>
  );
};

interface IntegrationSectionProps {
  title: string;
  integrations: MyIntegrationItem[];
  chipColor?: "primary" | "default";
  onConnect: (id: string) => void;
  onIntegrationClick?: (id: string) => void;
}

export const IntegrationSection: React.FC<IntegrationSectionProps> = ({
  title,
  integrations,
  chipColor = "default",
  onConnect,
  onIntegrationClick,
}) => {
  if (integrations.length === 0) return null;

  return (
    <div className="mb-8">
      <div className="mb-4 flex items-center gap-3 pl-4">
        <h2 className="text-base font-semibold">{title}</h2>
        <Chip
          size="sm"
          variant="soft"
          color={chipColor === "primary" ? "accent" : "default"}
        >
          {integrations.length}
        </Chip>
      </div>
      <div className="flex flex-col gap-2">
        {integrations.map((integration) => (
          <IntegrationRow
            key={integration.id}
            integration={integration}
            onConnect={onConnect}
            onClick={(id) => onIntegrationClick?.(id)}
          />
        ))}
      </div>
    </div>
  );
};
