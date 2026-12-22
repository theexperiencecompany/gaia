import { useRouter } from "expo-router";
import { News01Icon, Notification01Icon } from "@/components/icons";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";

const ICON = { size: 22, className: "text-zinc-300" } as const;

export default function AlertsRoute() {
  const router = useRouter();
  return (
    <SettingsScreen title="Briefings and alerts">
      <SettingsGroup>
        <SettingsRow
          label="Briefings"
          detail="Your daily brief and weekly digest"
          icon={<News01Icon {...ICON} />}
          pushes
          onPress={() => router.push("/settings/briefings")}
        />
        <SettingsRow
          label="Notifications"
          detail="Where GAIA reaches you, and quiet hours"
          icon={<Notification01Icon {...ICON} />}
          pushes
          onPress={() => router.push("/settings/notifications")}
        />
      </SettingsGroup>
    </SettingsScreen>
  );
}
