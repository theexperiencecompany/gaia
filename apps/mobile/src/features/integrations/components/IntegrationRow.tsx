import type { MyIntegrationItem } from "@gaia/shared/api/generated";
import { usesBearerAuth } from "@gaia/shared/integrations";
import {
  CONNECT_ACTION_LABEL,
  integrationConnectionState,
} from "@gaia/shared/utils";
import { useState } from "react";
import { View } from "react-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { cn } from "@/lib/utils";
import { useConnectApp } from "../hooks/useConnectApp";
import { canConnect, problemOf } from "../integration-state";
import { IntegrationIcon } from "./IntegrationIcon";

interface IntegrationRowProps {
  integration: MyIntegrationItem;
  onOpen: (id: string) => void;
}

/** An integration by name: the row opens it, its button connects it. */
export function IntegrationRow({ integration, onOpen }: IntegrationRowProps) {
  const connectApp = useConnectApp();
  const [isConnecting, setIsConnecting] = useState(false);
  const { id, name, iconUrl, category } = integration;
  const state = integrationConnectionState(integration.status);
  const problem = problemOf(integration);
  const open = () => onOpen(id);

  const connect = async () => {
    // Its key is asked for where there is room to explain it.
    if (usesBearerAuth(integration)) return open();
    setIsConnecting(true);
    await connectApp(integration);
    setIsConnecting(false);
  };

  return (
    <SettingsRow
      testID={`integration-${id}`}
      label={name}
      detail={problem}
      icon={
        <View className="size-8 items-center justify-center">
          <IntegrationIcon
            integrationId={id}
            iconUrl={iconUrl}
            category={category}
            size={28}
          />
        </View>
      }
      trailing={
        canConnect(integration) ? (
          <Button
            size="sm"
            shape="pill"
            variant={state === "disconnected" ? "accent-soft" : "warning-soft"}
            aria-label={`${CONNECT_ACTION_LABEL[state]} ${name}`}
            isPending={isConnecting}
            onPress={() => void connect()}
          >
            <Text>{CONNECT_ACTION_LABEL[state]}</Text>
          </Button>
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
      onPress={open}
    />
  );
}
