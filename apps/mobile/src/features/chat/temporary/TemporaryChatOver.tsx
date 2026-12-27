import { View } from "react-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";

/** In place of the message box once the temporary chat on screen has ended. */
export function TemporaryChatOver({ onNewChat }: { onNewChat: () => void }) {
  return (
    <View
      testID="temporary-chat-over"
      className="flex-row flex-wrap items-center justify-end gap-x-3 gap-y-2 rounded-3xl bg-card py-3 pr-3 pl-5"
    >
      <Text className="min-w-40 flex-1 text-base text-ink-body">
        This temporary chat is over, and I've deleted it.
      </Text>
      <Button variant="secondary" size="md" shape="pill" onPress={onNewChat}>
        <Text>New chat</Text>
      </Button>
    </View>
  );
}
