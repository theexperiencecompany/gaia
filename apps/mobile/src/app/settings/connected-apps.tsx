import type { MyIntegrationItem } from "@gaia/shared/api/generated";
import {
  CONNECT_ACTION_LABEL,
  INTEGRATION_STATE_ORDER,
  type IntegrationConnectionState,
  integrationConnectionState,
} from "@gaia/shared/utils";
import { useState } from "react";
import { Linking, View } from "react-native";
import { toast } from "sonner-native";
import { Text } from "@/components/card-kit/elements";
import { Spinner } from "@/components/card-kit/loading";
import { InternetIcon } from "@/components/icons";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import {
  SettingsError,
  SettingsSkeleton,
} from "@/features/settings/components/SettingsStates";
import { webUrl } from "@/lib/constants";
import { cn } from "@/lib/utils";
import { SearchField } from "@/ui/SearchField";

/** Web's sidebar dots: green when connected, amber when it needs the user again. */
const STATE_DOT: Record<IntegrationConnectionState, string | null> = {
  connected: "bg-success",
  pending: "bg-warning",
  expired: "bg-warning",
  disconnected: null,
};

const stateOrder = (item: MyIntegrationItem) =>
  INTEGRATION_STATE_ORDER[integrationConnectionState(item.status)];

function AppRow({ app }: { app: MyIntegrationItem }) {
  const { connectIntegration } = useIntegrations();
  const [isConnecting, setIsConnecting] = useState(false);
  const state = integrationConnectionState(app.status);
  const isConnected = state === "connected";
  const isSetupMissing = !isConnected && app.instanceSetupRequired;
  const canConnect =
    !isConnected &&
    !isSetupMissing &&
    (app.source === "custom" || app.available || state !== "disconnected");

  const connect = async () => {
    // A pasted token has no field here; web asks for it.
    if (app.authType === "bearer") {
      await Linking.openURL(
        webUrl(`/integrations?id=${encodeURIComponent(app.id)}`),
      );
      return;
    }
    setIsConnecting(true);
    try {
      const { status } = await connectIntegration(app.id);
      if (status === "connected") toast.success(`Connected to ${app.name}`);
      else if (status === "error") toast.error(`Couldn't connect ${app.name}`);
    } catch (error) {
      toast.error(
        `Couldn't connect ${app.name}`,
        error instanceof Error ? { description: error.message } : undefined,
      );
    } finally {
      setIsConnecting(false);
    }
  };

  return (
    <SettingsRow
      label={app.name}
      detail={isSetupMissing ? "Not set up on this server" : undefined}
      icon={
        <View className="size-8 items-center justify-center">
          <IntegrationIcon
            integrationId={app.id}
            iconUrl={app.iconUrl}
            category={app.category}
            size={28}
          />
        </View>
      }
      trailing={
        isConnecting ? (
          <Spinner size="sm" />
        ) : (
          <View className="flex-row items-center gap-2.5">
            {canConnect && (
              <Text className="text-sm text-accent">
                {CONNECT_ACTION_LABEL[state]}
              </Text>
            )}
            {app.isPublic && <InternetIcon size={16} className="text-accent" />}
            {STATE_DOT[state] && (
              <View
                accessibilityLabel={isConnected ? "Connected" : undefined}
                className={cn("size-2 rounded-full", STATE_DOT[state])}
              />
            )}
          </View>
        )
      }
      onPress={canConnect && !isConnecting ? () => void connect() : undefined}
    />
  );
}

export default function ConnectedAppsRoute() {
  const { integrations, isPending, isError, refetch } = useIntegrations();
  const [search, setSearch] = useState("");
  const query = search.trim().toLowerCase();
  const apps = integrations
    .filter((app) => app.name.toLowerCase().includes(query))
    .sort(
      (a, b) => stateOrder(a) - stateOrder(b) || a.name.localeCompare(b.name),
    );

  const renderApps = () => {
    if (isPending) return <SettingsSkeleton rows={8} />;
    if (isError && integrations.length === 0)
      return <SettingsError onRetry={() => void refetch()} />;
    if (apps.length === 0)
      return <Text className="text-center text-zinc-400">No apps found</Text>;
    return (
      <SettingsGroup>
        {apps.map((app) => (
          <AppRow key={app.id} app={app} />
        ))}
      </SettingsGroup>
    );
  };

  return (
    <SettingsScreen title="Connected apps">
      <SearchField label="Search apps" value={search} onChange={setSearch} />
      {renderApps()}
    </SettingsScreen>
  );
}
