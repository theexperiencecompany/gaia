import type { MyIntegrationItem } from "@gaia/shared/api/generated";
import {
  CONNECT_ACTION_LABEL,
  INTEGRATION_STATE_ORDER,
  type IntegrationConnectionState,
  integrationConnectionState,
} from "@gaia/shared/utils";
import { useState } from "react";
import { Linking, View } from "react-native";
import { Text } from "@/components/card-kit/elements";
import { Spinner } from "@/components/card-kit/loading";
import { InternetIcon } from "@/components/icons";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { useConnectApp } from "@/features/integrations/hooks/useConnectApp";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { GaiaNote } from "@/features/mascot/notes/GaiaNote";
import { NOTES, nothingCalled } from "@/features/mascot/notes/notes";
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
  const connectApp = useConnectApp();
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
    await connectApp(app);
    setIsConnecting(false);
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
  const connectApp = useConnectApp();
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
      return (
        <GaiaNote
          testID="apps-nothing-found"
          {...nothingCalled(search, "Try fewer letters.")}
          action={{ label: "Show all apps", onPress: () => setSearch("") }}
        />
      );
    return (
      <SettingsGroup>
        {apps.map((app) => (
          <AppRow key={app.id} app={app} />
        ))}
      </SettingsGroup>
    );
  };

  const hasNone =
    !isPending &&
    integrations.length > 0 &&
    integrations.every(
      ({ status }) => integrationConnectionState(status) === "disconnected",
    );
  return (
    <SettingsScreen title="Connected apps">
      {hasNone && !query ? (
        <GaiaNote
          testID="apps-none"
          {...NOTES.noApps}
          action={{
            label: "Connect Gmail",
            onPress: () => void connectApp({ id: "gmail" }),
          }}
        />
      ) : null}
      <SearchField label="Search apps" value={search} onChange={setSearch} />
      {renderApps()}
    </SettingsScreen>
  );
}
