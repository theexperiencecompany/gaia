"use client";

import { Skeleton } from "@heroui/react";
import { CheckmarkCircle02Icon } from "@icons";
import type { ConnectorCardInfo } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { connectedAsLabel } from "@shared/settings";
import { TruncatedText } from "@/components/shared/TruncatedText";
import { ConnectorKeyInfo } from "@/features/integrations/components/ConnectorKeyInfo";
import { usePrimaryAccountName } from "@/features/integrations/hooks/usePrimaryAccountName";
import { firstKeyMethod } from "@/features/integrations/utils/connectMethods";

interface ConnectorDetailsProps {
  integrationId: string;
  connector: ConnectorCardInfo;
  isConnected: boolean;
}

function ConnectedAs({ integrationId }: { integrationId: string }) {
  const { name, isLoading } = usePrimaryAccountName(integrationId);
  if (isLoading) return <Skeleton className="mt-3 h-10 w-full rounded-2xl" />;
  if (!name) return null;
  return (
    <div
      className={surfaceVariants({
        size: "sm",
        className: "mt-3 flex items-center gap-2 text-sm text-ink-body",
      })}
    >
      <CheckmarkCircle02Icon className="size-4 shrink-0 text-success" />
      <TruncatedText>{connectedAsLabel(name)}</TruncatedText>
    </div>
  );
}

/** A connector's key details: where the key goes before connecting, whose account after. */
export function ConnectorDetails({
  integrationId,
  connector,
  isConnected,
}: ConnectorDetailsProps) {
  if (isConnected) return <ConnectedAs integrationId={integrationId} />;
  return (
    <div className={surfaceVariants({ size: "sm", className: "mt-3" })}>
      <ConnectorKeyInfo
        connector={connector}
        keyMethod={firstKeyMethod(connector)}
      />
    </div>
  );
}
