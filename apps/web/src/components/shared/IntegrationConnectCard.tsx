import { surfaceVariants } from "@shared/cards/surface";
import type React from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { cn } from "@/lib/utils";

interface IntegrationConnectCardProps {
  icon: React.ReactNode;
  title: string;
  description: string;
  buttonText: string;
  integrationId: string;
  outlined?: boolean;
  small?: boolean;
}

export const IntegrationConnectCard: React.FC<IntegrationConnectCardProps> = ({
  icon,
  title,
  description,
  buttonText,
  integrationId,
  outlined = false,
  small = false,
}) => {
  const { connectIntegration } = useIntegrations();

  const handleConnect = async () => {
    try {
      await connectIntegration(integrationId);
    } catch (error) {
      console.error(`Failed to connect ${integrationId}:`, error);
    }
  };

  return (
    <div
      className={cn(
        "flex flex-col items-center justify-center gap-1",
        outlined &&
          surfaceVariants({
            tone: "panel",
            className: "border border-dashed border-line-strong",
          }),
      )}
    >
      <div className="mb-2">{icon}</div>
      <div className="text-center">
        <p className={`${small && "text-sm"} font-medium text-foreground`}>
          {title}
        </p>
        <p
          className={`${small ? "text-xs" : "text-sm"} text-sm text-ink-faint`}
        >
          {description}
        </p>
      </div>
      <GaiaButton
        onPress={handleConnect}
        size={small ? "sm" : "md"}
        className="mt-2 px-4"
        variant="primary"
      >
        {buttonText}
      </GaiaButton>
    </div>
  );
};
