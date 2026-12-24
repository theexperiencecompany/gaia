import Constants from "expo-constants";
import { Image } from "expo-image";
import { type Href, useRouter } from "expo-router";
import type { ReactNode } from "react";
import { View } from "react-native";
import { Text } from "@/components/card-kit/elements";
import { Skeleton } from "@/components/card-kit/loading";
import { Avatar } from "@/components/card-kit/media";
import {
  BrainIcon,
  Briefcase01Icon,
  BubbleChatIcon,
  ChartRingIcon,
  ConnectIcon,
  Contact01Icon,
  CreditCardIcon,
  CustomerSupportIcon,
  type GaiaIconComponent,
  MapsIcon,
  News01Icon,
  Notification01Icon,
  PencilEdit02Icon,
  PuzzleIcon,
  QuillWrite01Icon,
  Settings01Icon,
  ZapIcon,
} from "@/components/icons";
import { useAppIconStore } from "@/features/app-icon/app-icon-store";
import { APP_ICONS } from "@/features/app-icon/catalog";
import { usePlan } from "@/features/billing/usePlan";
import { MascotStill } from "@/features/mascot/components/MascotStill";
import { useMyMascot } from "@/features/mascot/hooks/useMyMascot";
import { PreferenceRow } from "@/features/settings/components/PreferenceRow";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import { useSessionStore } from "@/lib/session";

const PICTURE = 30;

/** Every row's picture is as wide, so the labels line up. */
const Slot = ({ children }: { children: ReactNode }) => (
  <View className="size-8 items-center justify-center">{children}</View>
);

const Glyph = ({ icon: Icon }: { icon: GaiaIconComponent }) => (
  <Slot>
    <Icon size={22} className="text-zinc-300" />
  </Slot>
);

interface PageRowProps {
  label: string;
  detail?: string;
  icon: GaiaIconComponent;
  opens: Href;
}

function PageRow({ label, detail, icon, opens }: PageRowProps) {
  const router = useRouter();
  return (
    <SettingsRow
      label={label}
      detail={detail}
      icon={<Glyph icon={icon} />}
      pushes
      onPress={() => router.push(opens)}
    />
  );
}

function PlanRow() {
  const router = useRouter();
  const { plan, status, isError, refetch } = usePlan();
  // A self-hosted server sells nothing: there is no plan to open.
  const isIncluded = status?.plan_type === "pro" && !status.subscription;
  const open = () => router.push("/settings/plan");
  return (
    <SettingsRow
      label="Plan"
      icon={<Glyph icon={CreditCardIcon} />}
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
          <Text className="text-zinc-400">{plan.summary}</Text>
        ) : isError ? null : (
          <Skeleton className="h-4 w-20 rounded-full" />
        )
      }
      testID="settings-plan"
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
    <>
      <SettingsRow
        testID="settings-customise-gaia"
        label="Customise GAIA"
        icon={
          <Slot>
            <MascotStill look={mascot} size={PICTURE} />
          </Slot>
        }
        trailing={<Text className="text-zinc-400">{mascot.name}</Text>}
        pushes
        onPress={() => router.push("/wardrobe")}
      />
      {canChangeIcon ? (
        <SettingsRow
          testID="settings-app-icon"
          label="App icon"
          icon={
            <Slot>
              <Image
                source={APP_ICONS.find(({ id }) => id === icon)?.picture}
                style={{ width: PICTURE, height: PICTURE }}
              />
            </Slot>
          }
          pushes
          onPress={() => router.push("/settings/app-icon")}
        />
      ) : null}
    </>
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
        <PageRow
          label="Profile card"
          icon={Contact01Icon}
          opens="/settings/profile-card"
        />
        <PreferenceRow
          preference="profession"
          icon={<Glyph icon={Briefcase01Icon} />}
        />
      </SettingsGroup>

      <SettingsGroup title="Your GAIA">
        <GaiaRows />
        <PreferenceRow
          preference="response_style"
          icon={<Glyph icon={QuillWrite01Icon} />}
        />
        <PageRow
          label="Custom instructions"
          icon={PencilEdit02Icon}
          opens="/settings/instructions"
        />
        <PageRow label="Memories" icon={BrainIcon} opens="/settings/memories" />
        <PageRow label="Skills" icon={ZapIcon} opens="/settings/skills" />
      </SettingsGroup>

      <SettingsGroup title="Notifications and briefings">
        <PageRow
          label="Notifications"
          icon={Notification01Icon}
          opens="/settings/notifications"
        />
        <PageRow
          label="Briefings"
          icon={News01Icon}
          opens="/settings/briefings"
        />
        <PageRow
          label="Postmarks"
          icon={MapsIcon}
          opens="/settings/postmarks"
        />
      </SettingsGroup>

      <SettingsGroup title="Connections">
        <PageRow
          label="Integrations"
          detail="Gmail, Notion and other apps GAIA works in"
          icon={PuzzleIcon}
          opens="/integrations"
        />
        <PageRow
          label="Chat apps"
          detail="Talk to GAIA on WhatsApp, Telegram and more"
          icon={BubbleChatIcon}
          opens="/settings/chat-apps"
        />
        <PageRow
          label="Connected apps"
          detail="Claude, ChatGPT and others that use your GAIA"
          icon={ConnectIcon}
          opens="/settings/connected-apps"
        />
      </SettingsGroup>

      <SettingsGroup title="Plan and usage">
        <PlanRow />
        <PageRow label="Usage" icon={ChartRingIcon} opens="/settings/usage" />
      </SettingsGroup>

      <View className="gap-3">
        <SettingsGroup>
          <PageRow label="App" icon={Settings01Icon} opens="/settings/app" />
          <PageRow
            label="Help and feedback"
            icon={CustomerSupportIcon}
            opens="/settings/help"
          />
        </SettingsGroup>
        <Text className="text-center text-xs text-zinc-500">
          Version {Constants.expoConfig?.version}
        </Text>
      </View>
    </SettingsScreen>
  );
}
