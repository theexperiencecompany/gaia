import { useQuery } from "@tanstack/react-query";
import Constants from "expo-constants";
import { Image } from "expo-image";
import { useRouter } from "expo-router";
import { View } from "react-native";
import { Text } from "@/components/card-kit/elements";
import { Skeleton } from "@/components/card-kit/loading";
import { Avatar } from "@/components/card-kit/media";
import {
  ChartRingIcon,
  ConnectIcon,
  Contact01Icon,
  CreditCardIcon,
  CustomerSupportIcon,
  MagicWand01Icon,
  Notification01Icon,
  Settings01Icon,
} from "@/components/icons";
import { useAppIconStore } from "@/features/app-icon/app-icon-store";
import { APP_ICONS } from "@/features/app-icon/catalog";
import { MascotStill } from "@/features/mascot/components/MascotStill";
import { useMyMascot } from "@/features/mascot/hooks/useMyMascot";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import {
  planName,
  subscriptionStatusQuery,
} from "@/features/settings/settings-api";
import { useSessionStore } from "@/lib/session";

const ICON = { size: 22, className: "text-zinc-300" } as const;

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
          <Text className="text-zinc-400">{planName(data)}</Text>
        ) : null
      }
    />
  );
}

/** Their own GAIA, and the one on the home screen. */
function GaiaRows() {
  const router = useRouter();
  const mascot = useMyMascot();
  const canChangeIcon = useAppIconStore(({ changer }) => changer !== null);
  const icon = useAppIconStore((state) => state.icon);
  return (
    <SettingsGroup>
      <SettingsRow
        testID="settings-customise-gaia"
        label="Customise GAIA"
        detail={mascot.name}
        icon={
          <View className="size-12 items-center justify-center">
            <MascotStill look={mascot} size={36} />
          </View>
        }
        pushes
        onPress={() => router.push("/wardrobe")}
      />
      {canChangeIcon ? (
        <SettingsRow
          testID="settings-app-icon"
          label="App icon"
          icon={
            <View className="size-12 items-center justify-center">
              <Image
                source={APP_ICONS.find(({ id }) => id === icon)?.picture}
                style={{ width: 36, height: 36 }}
              />
            </View>
          }
          pushes
          onPress={() => router.push("/settings/app-icon")}
        />
      ) : null}
    </SettingsGroup>
  );
}

export default function SettingsRoute() {
  const router = useRouter();
  const user = useSessionStore((state) => state.session?.user);
  if (!user) return null;

  return (
    <SettingsScreen title="Settings" testID="settings-screen">
      <SettingsGroup>
        <SettingsRow
          label={user.name}
          detail={user.email}
          icon={
            <Avatar
              src={user.picture}
              name={user.name}
              className="size-12 text-xl"
            />
          }
          pushes
          onPress={() => router.push("/settings/account")}
        />
        <SettingsRow
          label="Profile card"
          icon={<Contact01Icon {...ICON} />}
          pushes
          onPress={() => router.push("/settings/profile-card")}
        />
      </SettingsGroup>

      <GaiaRows />

      <SettingsGroup>
        <SettingsRow
          label="Personalize"
          icon={<MagicWand01Icon {...ICON} />}
          pushes
          onPress={() => router.push("/settings/personalize")}
        />
        <SettingsRow
          label="Briefings and alerts"
          icon={<Notification01Icon {...ICON} />}
          pushes
          onPress={() => router.push("/settings/alerts")}
        />
        <SettingsRow
          label="Connections"
          icon={<ConnectIcon {...ICON} />}
          pushes
          onPress={() => router.push("/settings/connections")}
        />
      </SettingsGroup>

      <SettingsGroup>
        <PlanRow />
        <SettingsRow
          label="Usage"
          icon={<ChartRingIcon {...ICON} />}
          pushes
          onPress={() => router.push("/settings/usage")}
        />
      </SettingsGroup>

      <View className="gap-3">
        <SettingsGroup>
          <SettingsRow
            label="App"
            icon={<Settings01Icon {...ICON} />}
            pushes
            onPress={() => router.push("/settings/app")}
          />
          <SettingsRow
            label="Help and feedback"
            icon={<CustomerSupportIcon {...ICON} />}
            pushes
            onPress={() => router.push("/settings/help")}
          />
        </SettingsGroup>
        <Text className="text-center text-xs text-zinc-500">
          Version {Constants.expoConfig?.version}
        </Text>
      </View>
    </SettingsScreen>
  );
}
