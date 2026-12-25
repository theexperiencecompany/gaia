import { Redirect, Stack } from "expo-router";
import { useSessionStore } from "@/lib/session";
import { colors } from "@/ui/theme";

export default function SettingsLayout() {
  const session = useSessionStore((state) => state.session);
  if (!session) return <Redirect href="/login" />;
  if (session.user.eraseAfter) return <Redirect href="/" />;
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
