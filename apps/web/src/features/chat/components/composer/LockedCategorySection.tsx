import { SquareLock01Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import type React from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";

import type { SlashCommandMatch } from "../../hooks/useSlashCommands";

interface LockedCategorySectionProps {
  category: string;
  tools: SlashCommandMatch[];
  requiredIntegration: {
    id: string;
    name: string; // Display name from backend - single source of truth
  };
  onConnect?: () => void;
}

export const LockedCategorySection: React.FC<LockedCategorySectionProps> = ({
  tools,
  requiredIntegration,
  onConnect,
}) => {
  const { connectIntegration, integrations } = useIntegrations();

  const integration = integrations.find(
    (int) => int.id.toLowerCase() === requiredIntegration.id.toLowerCase(),
  );

  const handleConnect = async () => {
    try {
      await connectIntegration(requiredIntegration.id);
      onConnect?.();
    } catch (error) {
      console.error("Failed to connect integration:", error);
    }
  };

  const isConnected = integration?.status === "connected";

  return (
    <div className="mx-2 mt-4 mb-2">
      <div
        className={surfaceVariants({
          size: "sm",
          className: "flex items-center justify-between",
        })}
      >
        <div className="flex items-center gap-3">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-danger-soft">
            <SquareLock01Icon className="h-4 w-4 text-danger" />
          </div>
          <div>
            <div className="text-sm font-medium text-ink">
              {tools.length} {requiredIntegration.name} tools locked
            </div>
            <div className="text-xs text-ink-faint">
              Requires {requiredIntegration.name} connection
            </div>
          </div>
        </div>

        {!isConnected && (
          <GaiaButton size="sm" variant="accent-soft" onPress={handleConnect}>
            <IntegrationIcon
              integrationId={requiredIntegration.id}
              iconUrl={integration?.iconUrl}
              size={16}
            />
            Connect
          </GaiaButton>
        )}
      </div>
    </div>
  );
};
