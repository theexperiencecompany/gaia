import type { MyIntegrationItem } from "@gaia/shared/api/generated";
import {
  READ_ISSUE_CHIPS,
  SIGNED_OUT_CHIP,
  usesBearerAuth,
} from "@gaia/shared/integrations";
import {
  CONNECT_ACTION_LABEL,
  integrationConnectionState,
} from "@gaia/shared/utils";
import { useState } from "react";
import { Linking, View } from "react-native";
import { Text } from "@/components/card-kit/elements";
import { Spinner } from "@/components/card-kit/loading";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { webUrl } from "@/lib/constants";
import { cn } from "@/lib/utils";
import { useConnectApp } from "../hooks/useConnectApp";
import { IntegrationIcon } from "./IntegrationIcon";

/** What keeps an integration from working, when something does. */
function problemOf(integration: MyIntegrationItem): string | undefined {
  const state = integrationConnectionState(integration.status);
  if (state === "expired") return SIGNED_OUT_CHIP;
  if (state === "connected")
    return integration.readIssue
      ? READ_ISSUE_CHIPS[integration.readIssue]
      : undefined;
  return integration.instanceSetupRequired
    ? "Not set up on this server"
    : undefined;
}

export function IntegrationRow({
  integration,
}: {
  integration: MyIntegrationItem;
}) {
  const connectApp = useConnectApp();
  const [isConnecting, setIsConnecting] = useState(false);
  const state = integrationConnectionState(integration.status);
  const problem = problemOf(integration);
  const canConnect =
    state !== "connected" &&
    !integration.instanceSetupRequired &&
    (integration.source === "custom" ||
      integration.available ||
      state !== "disconnected");

  const connect = async () => {
    if (usesBearerAuth(integration)) {
      await Linking.openURL(
        webUrl(`/integrations?id=${encodeURIComponent(integration.id)}`),
      );
      return;
    }
    setIsConnecting(true);
    await connectApp(integration);
    setIsConnecting(false);
  };

  return (
    <SettingsRow
      testID={`integration-${integration.id}`}
      label={integration.name}
      detail={problem}
      icon={
        <View className="size-8 items-center justify-center">
          <IntegrationIcon
            integrationId={integration.id}
            iconUrl={integration.iconUrl}
            category={integration.category}
            size={28}
          />
        </View>
      }
      trailing={
        isConnecting ? (
          <Spinner size="sm" />
        ) : canConnect ? (
          <Text className="text-sm text-accent">
            {CONNECT_ACTION_LABEL[state]}
          </Text>
        ) : state === "connected" ? (
          <View
            accessibilityLabel="Connected"
            className={cn(
              "size-2 rounded-full",
              problem ? "bg-warning" : "bg-success",
            )}
          />
        ) : null
      }
      onPress={canConnect && !isConnecting ? () => void connect() : undefined}
    />
  );
}
