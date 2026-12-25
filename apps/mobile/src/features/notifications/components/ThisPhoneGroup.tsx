import { NOTIFICATION_CHANNEL_LABELS } from "@gaia/shared/constants/channels";
import { useState } from "react";
import { Linking, Platform } from "react-native";
import { toast } from "sonner-native";
import { Text } from "@/components/card-kit/elements";
import { Notification01Icon } from "@/components/icons";
import { ChoiceSheet } from "@/features/settings/components/ChoiceSheet";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsSwitchRow } from "@/features/settings/components/SettingsSwitchRow";
import { useReachPlaces } from "@/features/settings/hooks/useReachPlaces";
import { holdWhile } from "@/lib/holds";
import {
  requestNotifications,
  setPhoneOff,
  usePhoneNotificationsStore,
} from "../phone-notifications";

const SYSTEM_SETTINGS =
  Platform.OS === "ios" ? "iPhone Settings" : "Android settings";

const icon = <Notification01Icon size={24} className="text-ink-body" />;

/** This phone's own switch, and which of the user's places GAIA messages first. */
export function ThisPhoneGroup() {
  const { permission, isOff } = usePhoneNotificationsStore();
  const { places, putFirst } = useReachPlaces();
  const [isChoosing, setIsChoosing] = useState(false);
  const isOn = permission === "granted" && !isOff;

  const turn = (on: boolean) => {
    const change: Promise<unknown> =
      on && permission === "undecided"
        ? requestNotifications()
        : setPhoneOff(!on);
    holdWhile(change).catch((error: unknown) => {
      console.warn("[notifications] switch failed:", error);
      toast.error(`Couldn't turn notifications ${on ? "on" : "off"}`, {
        description: "Check your connection and try again.",
      });
    });
  };

  return (
    <SettingsGroup
      footer={
        places && places.length > 1
          ? "GAIA messages you in one place, never in all of them."
          : undefined
      }
    >
      {permission === "denied" ? (
        <SettingsRow
          label="This phone"
          detail={`Off in ${SYSTEM_SETTINGS}`}
          icon={icon}
          testID="this-phone-denied"
          pushes
          onPress={() => void Linking.openSettings()}
        />
      ) : (
        <SettingsSwitchRow
          label="This phone"
          icon={icon}
          testID="toggle-this-phone"
          value={isOn}
          onChange={turn}
        />
      )}
      {places && places.length > 1 ? (
        <SettingsRow
          label="Message me on"
          testID="first-place"
          trailing={
            <Text className="text-ink-muted">
              {NOTIFICATION_CHANNEL_LABELS[places[0]]}
            </Text>
          }
          pushes
          onPress={() => setIsChoosing(true)}
        />
      ) : null}
      <ChoiceSheet
        title="Message me on"
        isOpen={isChoosing}
        choices={(places ?? []).map((place) => ({
          value: place,
          label: NOTIFICATION_CHANNEL_LABELS[place],
        }))}
        selected={places?.[0]}
        onSelect={putFirst}
        onClose={() => setIsChoosing(false)}
      />
    </SettingsGroup>
  );
}
