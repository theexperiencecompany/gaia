import type { ConnectedAppResponse } from "@gaia/shared/api/generated";
import {
  ACCESS_LABELS,
  disconnectQuestion,
  useConnectedApps,
} from "@gaia/shared/settings";
import { useState } from "react";
import { Alert } from "react-native";
import { toast } from "sonner-native";
import { Spinner } from "@/components/card-kit/loading";
import { Avatar } from "@/components/card-kit/media";
import { GaiaNote } from "@/features/mascot/notes/GaiaNote";
import { NOTES } from "@/features/mascot/notes/notes";
import { ConnectedAppSheet } from "@/features/settings/components/connected-apps/ConnectedAppSheet";
import { ServerAddress } from "@/features/settings/components/connected-apps/ServerAddress";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import {
  SettingsError,
  SettingsSkeleton,
} from "@/features/settings/components/SettingsStates";
import { connectedAppsApi } from "@/features/settings/settings-api";

/** Apps like Claude, ChatGPT and Cursor that they let use their GAIA; the ones GAIA uses are under Integrations. */
export default function ConnectedAppsRoute() {
  const {
    apps,
    isError,
    error,
    refetch,
    disconnect,
    disconnectingId,
    makeReadOnly,
    makingReadOnlyId,
  } = useConnectedApps(connectedAppsApi, { refetchesOnReturn: true });
  const [picked, setPicked] = useState<ConnectedAppResponse>();
  const [isOpen, setIsOpen] = useState(false);

  const limit = ({ grant_id, app }: ConnectedAppResponse) => {
    setIsOpen(false);
    makeReadOnly(grant_id, {
      onError: () => toast.error(`Couldn't change what ${app.name} can do`),
    });
  };
  const confirmDisconnect = ({ grant_id, app }: ConnectedAppResponse) => {
    const { title, message } = disconnectQuestion(app.name);
    Alert.alert(title, message, [
      { text: "Cancel", style: "cancel" },
      {
        text: "Disconnect",
        style: "destructive",
        onPress: () => {
          setIsOpen(false);
          disconnect(grant_id, {
            onError: () => toast.error(`Couldn't disconnect ${app.name}`),
          });
        },
      },
    ]);
  };

  const renderApps = () => {
    if (!apps)
      return isError ? (
        <SettingsError error={error} onRetry={() => void refetch()} />
      ) : (
        <SettingsSkeleton rows={3} />
      );
    if (apps.length === 0)
      return (
        <GaiaNote testID="connected-apps-none" {...NOTES.noConnectedApps} />
      );
    return (
      <SettingsGroup title="Apps you let in">
        {apps.map((connected) => {
          const { grant_id, app, access } = connected;
          const isBusy =
            grant_id === disconnectingId || grant_id === makingReadOnlyId;
          return (
            <SettingsRow
              key={grant_id}
              testID={`connected-app-${grant_id}`}
              label={app.name}
              detail={ACCESS_LABELS[access]}
              icon={
                <Avatar
                  src={app.logo_uri}
                  name={app.name}
                  className="size-8 rounded-lg text-base"
                />
              }
              isDisabled={isBusy}
              trailing={isBusy ? <Spinner size="sm" /> : undefined}
              pushes={!isBusy}
              onPress={() => {
                setPicked(connected);
                setIsOpen(true);
              }}
            />
          );
        })}
      </SettingsGroup>
    );
  };

  return (
    <SettingsScreen title="Connected apps">
      <ServerAddress />
      {renderApps()}
      <ConnectedAppSheet
        connected={picked}
        isOpen={isOpen}
        onMakeReadOnly={limit}
        onDisconnect={confirmDisconnect}
        onClose={() => setIsOpen(false)}
      />
    </SettingsScreen>
  );
}
