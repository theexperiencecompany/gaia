import { useRouter } from "expo-router";
import { BubbleChatIcon, ConnectIcon } from "@/components/icons";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";

export default function ConnectionsRoute() {
  const router = useRouter();
  return (
    <SettingsScreen title="Connections">
      <SettingsGroup>
        <SettingsRow
          label="Connected apps"
          detail="Gmail, Calendar, Notion and the rest"
          icon={<ConnectIcon size={22} className="text-ink-body" />}
          pushes
          onPress={() => router.push("/settings/connected-apps")}
        />
        <SettingsRow
          label="Chat apps"
          detail="Talk to GAIA on WhatsApp, Telegram and more"
          icon={<BubbleChatIcon size={22} className="text-ink-body" />}
          pushes
          onPress={() => router.push("/settings/chat-apps")}
        />
      </SettingsGroup>
    </SettingsScreen>
  );
}
