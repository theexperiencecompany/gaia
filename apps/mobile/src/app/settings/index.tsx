import Constants from "expo-constants";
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
import { usePlan } from "@/features/billing/usePlan";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import { useSessionStore } from "@/lib/session";

const ICON = { size: 22, className: "text-ink-body" } as const;

function PlanRow() {
  const router = useRouter();
  const { plan, status, isError, refetch } = usePlan();
  // A self-hosted server sells nothing: there is no plan to open.
  const isIncluded = status?.plan_type === "pro" && !status.subscription;
  const open = () => router.push("/settings/plan");
  return (
    <SettingsRow
      label="Plan"
      icon={<CreditCardIcon {...ICON} />}
      detail={
        plan?.problem ??
        (isError && !plan ? "Couldn't load. Tap to try again." : undefined)
      }
      pushes={Boolean(plan) && !isIncluded}
      onPress={
        plan
          ? isIncluded
            ? undefined
            : open
          : isError
            ? () => void refetch()
            : undefined
      }
      trailing={
        plan ? (
          <Text className="text-ink-muted">{plan.summary}</Text>
        ) : isError ? null : (
          <Skeleton className="h-4 w-20 rounded-full" />
        )
      }
      testID="settings-plan"
    />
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
        <Text className="text-center text-xs text-ink-faint">
          Version {Constants.expoConfig?.version}
        </Text>
      </View>
    </SettingsScreen>
  );
}
