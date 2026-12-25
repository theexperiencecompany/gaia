"use client";

import { Chip, Spinner } from "@heroui/react";
import type { ConnectedAppResponse } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { FIXED_LOCALE, formatDate } from "@shared/utils";
import { formatDistanceToNow } from "date-fns";
import { ConfirmationDialog } from "@/components/shared/ConfirmationDialog";
import { EmptyState } from "@/components/shared/EmptyState";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { SettingsRow } from "@/features/settings/components/ui/SettingsRow";
import { SettingsSection } from "@/features/settings/components/ui/SettingsSection";
import { useConfirmation } from "@/hooks/useConfirmation";
import { ACCESS_LABELS } from "../constants";
import { useConnectedApps } from "../hooks/useConnectedApps";
import { AppLogo } from "./AppLogo";

function appDescription(app: ConnectedAppResponse): string {
  const connected = `Connected ${formatDate(app.connected_at, "long", { locale: FIXED_LOCALE })}`;
  // last_used_at is the last connect or token refresh, not the last request, so it reads as activity.
  if (!app.last_used_at) return `${connected}.`;
  const lastActive = formatDistanceToNow(new Date(app.last_used_at), {
    addSuffix: true,
  });
  return `${connected}. Last active ${lastActive}.`;
}

export function ConnectedAppsList() {
  const {
    apps,
    isLoading,
    isError,
    refetch,
    disconnect,
    disconnectingId,
    makeReadOnly,
    makingReadOnlyId,
  } = useConnectedApps();
  const { confirm, confirmationProps } = useConfirmation();

  const confirmDisconnect = async (app: ConnectedAppResponse) => {
    const confirmed = await confirm({
      title: `Disconnect ${app.app.name}?`,
      message: `${app.app.name} loses access to your GAIA right away. To use it again, connect it from the app.`,
      confirmText: "Disconnect",
      variant: "destructive",
    });
    if (confirmed) disconnect(app.grant_id);
  };

  if (isLoading) {
    return (
      <div className="flex justify-center py-10">
        <Spinner />
      </div>
    );
  }

  if (isError) {
    return (
      <div
        className={surfaceVariants({
          size: "lg",
          className:
            "flex flex-col items-center gap-3 text-center text-sm text-ink-muted",
        })}
      >
        <span>Couldn&apos;t load your connected apps.</span>
        <GaiaButton
          size="sm"
          variant="default-soft"
          onPress={() => void refetch()}
        >
          Retry
        </GaiaButton>
      </div>
    );
  }

  if (apps.length === 0) {
    return (
      <EmptyState
        pose="plug"
        title="No apps connected yet"
        description="Apps you let into GAIA show up here."
        className={surfaceVariants({ pad: "none" })}
      />
    );
  }

  return (
    <SettingsSection>
      {apps.map((app) => (
        <SettingsRow
          key={app.grant_id}
          icon={
            <AppLogo name={app.app.name} logoUri={app.app.logo_uri} size="sm" />
          }
          label={app.app.name}
          description={appDescription(app)}
        >
          <div className="flex items-center gap-2">
            <Chip size="sm" variant="secondary">
              {ACCESS_LABELS[app.access]}
            </Chip>
            {app.access === "read_write" && (
              <GaiaButton
                size="sm"
                variant="default-soft"
                isPending={makingReadOnlyId === app.grant_id}
                onPress={() => makeReadOnly(app.grant_id)}
              >
                Make read only
              </GaiaButton>
            )}
            <GaiaButton
              size="sm"
              variant="danger-soft"
              isPending={disconnectingId === app.grant_id}
              onPress={() => void confirmDisconnect(app)}
            >
              Disconnect
            </GaiaButton>
          </div>
        </SettingsRow>
      ))}
      <ConfirmationDialog {...confirmationProps} />
    </SettingsSection>
  );
}
