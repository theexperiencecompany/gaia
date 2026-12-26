import { Alert } from "react-native";
import { toast } from "sonner-native";
import { clearChats } from "@/features/chat/chat-stores";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import { ThemeRow } from "@/features/settings/components/ThemeRow";
import { queryClient } from "@/lib/query-client";

function confirmClear() {
  Alert.alert(
    "Clear saved chats?",
    "This removes the copies on this phone. Your chats stay in your account and load again.",
    [
      { text: "Cancel", style: "cancel" },
      {
        text: "Clear",
        style: "destructive",
        onPress: () => {
          clearChats();
          void queryClient.resetQueries({ queryKey: ["chat"] });
          toast.success("Saved chats cleared");
        },
      },
    ],
  );
}

export default function AppRoute() {
  return (
    <SettingsScreen title="App">
      <SettingsGroup>
        <ThemeRow />
      </SettingsGroup>
      <SettingsGroup footer="GAIA keeps your chats on this phone so they open instantly.">
        <SettingsRow
          label="Clear saved chats"
          isDanger
          onPress={confirmClear}
        />
      </SettingsGroup>
    </SettingsScreen>
  );
}
