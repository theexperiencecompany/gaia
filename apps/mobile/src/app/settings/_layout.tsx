import { Redirect, Stack } from "expo-router";
import { useSessionStore } from "@/lib/session";
import { useColors } from "@/ui/theme";

export default function SettingsLayout() {
  const colors = useColors();
  const session = useSessionStore((state) => state.session);
  if (!session) return <Redirect href="/login" />;
  return (
    <Stack
      key={session.user.id}
      screenOptions={{
        headerShown: false,
        contentStyle: { backgroundColor: colors.bg },
        animation: "default",
      }}
    />
  );
}
