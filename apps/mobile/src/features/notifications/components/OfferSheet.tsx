import { NOTIFICATION_CHANNEL_LABELS } from "@gaia/shared/constants/channels";
import { formatHour } from "@gaia/shared/utils";
import { View } from "react-native";
import { toast } from "sonner-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { RaisedButton } from "@/components/card-kit/raised-button";
import { Sheet } from "@/components/card-kit/sheet";
import { Notification01Icon } from "@/components/icons";
import { useQuietHours } from "@/features/settings/hooks/useQuietHours";
import { useReachPlaces } from "@/features/settings/hooks/useReachPlaces";
import { useOfferStore } from "../offer";
import { requestNotifications } from "../phone-notifications";

const close = () => useOfferStore.setState({ isOpen: false });

function agree(): void {
  close();
  requestNotifications().catch((error: unknown) => {
    console.warn("[notifications] could not be turned on:", error);
    toast.error("Couldn't turn on notifications", {
      description: "You can try again in Settings, Notifications.",
    });
  });
}

function OfferText() {
  const { hours } = useQuietHours();
  const { places } = useReachPlaces();
  const chatApp = places?.[0];
  return (
    <View className="items-center gap-4 px-4 pt-10" testID="offer-sheet">
      <Notification01Icon size={40} className="text-accent" />
      <Text className="text-center text-xl font-semibold">
        Want me to tell you when it's done?
      </Text>
      <Text className="text-center text-base text-zinc-400">
        I'll buzz this phone for reminders, finished work and anything that
        needs your OK.
        {hours?.enabled
          ? ` I stay quiet from ${formatHour(hours.start_hour)} to ${formatHour(hours.end_hour)}.`
          : ""}
      </Text>
      {chatApp && chatApp !== "mobile" ? (
        <Text className="text-center text-base text-zinc-400">
          {`I'll message you here instead of ${NOTIFICATION_CHANNEL_LABELS[chatApp]}. You can change that in Settings.`}
        </Text>
      ) : null}
    </View>
  );
}

/** What notifications are for, said before the system's prompt, which it shows only once. */
export function OfferSheet() {
  const isOpen = useOfferStore((state) => state.isOpen);
  return (
    <Sheet
      title="Notifications"
      isOpen={isOpen}
      onClose={close}
      trailing={
        <Button variant="ghost" inset="none" onPress={close}>
          <Text>Not now</Text>
        </Button>
      }
      footer={
        <RaisedButton
          testID="offer-continue"
          label="Continue"
          onPress={agree}
        />
      }
    >
      <OfferText />
    </Sheet>
  );
}
