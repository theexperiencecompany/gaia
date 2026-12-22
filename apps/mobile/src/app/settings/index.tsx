import { useQuery } from "@tanstack/react-query";
import Constants from "expo-constants";
import { useRouter } from "expo-router";
import { Alert, View } from "react-native";
import { toast } from "sonner-native";
import { Text } from "@/components/card-kit/elements";
import { Skeleton } from "@/components/card-kit/loading";
import { Avatar } from "@/components/card-kit/media";
import {
  BubbleChatIcon,
  ConnectIcon,
  CreditCardIcon,
  CustomerSupportIcon,
  Logout01Icon,
  Notification01Icon,
} from "@/components/icons";
import { signOut } from "@/features/auth/auth-store";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import { subscriptionStatusQuery } from "@/features/settings/settings-api";
import { useSessionStore } from "@/lib/session";

const ICON = { size: 22, className: "text-zinc-300" } as const;

function confirmSignOut() {
  Alert.alert("Sign out?", "You will need to sign in again on this phone.", [
    { text: "Cancel", style: "cancel" },
    {
      text: "Sign out",
      style: "destructive",
      onPress: () =>
        void signOut().catch(() => toast.error("Couldn't sign out")),
    },
  ]);
}

function PlanRow() {
  const { data, isPending, isError, refetch } = useQuery(
    subscriptionStatusQuery,
  );
  return (
    <SettingsRow
      label="Plan"
      icon={<CreditCardIcon {...ICON} />}
      detail={isError ? "Couldn't load. Tap to try again." : undefined}
      onPress={isError ? () => void refetch() : undefined}
      trailing={
        isPending ? (
          <Skeleton className="h-4 w-20 rounded-full" />
        ) : data ? (
          <Text className="text-zinc-400">
            {data.current_plan?.name ||
              (data.plan_type === "pro" ? "GAIA Pro" : "GAIA Free")}
          </Text>
        ) : null
      }
    />
  );
}

export default function SettingsRoute() {
  const router = useRouter();
  const user = useSessionStore((state) => state.session?.user);
  if (!user) return null;

  return (
    <SettingsScreen title="Settings" testID="settings-screen">
      <View className="items-center gap-1 py-2">
        <Avatar
          src={user.picture}
          name={user.name}
          className="mb-2 size-20 text-3xl"
        />
        <Text className="text-xl font-semibold">{user.name}</Text>
        <Text className="text-sm text-zinc-400">{user.email}</Text>
      </View>

      <SettingsGroup>
        <SettingsRow
          label="Notifications"
          icon={<Notification01Icon {...ICON} />}
          pushes
          onPress={() => router.push("/settings/notifications")}
        />
        <SettingsRow
          label="Connected apps"
          icon={<ConnectIcon {...ICON} />}
          pushes
          onPress={() => router.push("/settings/connected-apps")}
        />
        <SettingsRow
          label="Chat apps"
          icon={<BubbleChatIcon {...ICON} />}
          pushes
          onPress={() => router.push("/settings/chat-apps")}
        />
      </SettingsGroup>

      <SettingsGroup>
        <PlanRow />
        <SettingsRow
          label="Help and feedback"
          icon={<CustomerSupportIcon {...ICON} />}
          pushes
          onPress={() => router.push("/settings/help")}
        />
      </SettingsGroup>

      <View className="gap-3">
        <SettingsGroup>
          <SettingsRow
            label="Sign out"
            icon={<Logout01Icon size={22} className="text-danger" />}
            isDanger
            testID="settings-sign-out"
            onPress={confirmSignOut}
          />
        </SettingsGroup>
        <Text className="text-center text-xs text-zinc-500">
          Version {Constants.expoConfig?.version}
        </Text>
      </View>
    </SettingsScreen>
  );
}
