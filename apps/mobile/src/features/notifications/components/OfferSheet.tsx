import { View } from "react-native";
import { toast } from "sonner-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { RaisedButton } from "@/components/card-kit/raised-button";
import { Notification01Icon } from "@/components/icons";
import { SafeAreaView } from "@/components/safe-area-view";
import { PageSheet } from "@/ui/PageSheet";
import { notificationOffer, useOfferStore } from "../offer";

const close = () => useOfferStore.setState({ isOpen: false });

function agree(): void {
  close();
  notificationOffer.accept().catch((error: unknown) => {
    console.warn("[notifications] could not be turned on:", error);
    toast.error("Couldn't turn on notifications", {
      description: "You can try again in Settings, Notifications.",
    });
  });
}

/** What notifications are for, said before the system's prompt, which it shows only once. */
export function OfferSheet() {
  const { isOpen, movesHere } = useOfferStore();
  return (
    <PageSheet isOpen={isOpen} onClose={close} testID="offer-sheet">
      <SafeAreaView edges={["bottom"]} className="flex-1 bg-zinc-900">
        <View className="flex-1 items-center justify-center gap-4 px-8">
          <Notification01Icon size={48} className="text-accent" />
          <Text className="text-center text-2xl font-semibold">
            Can I reach you on this phone?
          </Text>
          <Text className="text-center text-base text-zinc-400">
            I'll only buzz when something's done, due, or needs you.
          </Text>
          {movesHere ? (
            <Text className="text-center text-base text-zinc-400">
              {movesHere}
            </Text>
          ) : null}
        </View>
        <View className="gap-3 p-4">
          <RaisedButton
            testID="offer-yes"
            label="Yes, reach me"
            onPress={agree}
          />
          <Button variant="ghost" fullWidth onPress={close}>
            <Text>Not now</Text>
          </Button>
        </View>
      </SafeAreaView>
    </PageSheet>
  );
}
