import {
  NOTIFICATION_CHANNEL_ICONS,
  NOTIFICATION_CHANNEL_LABELS,
} from "@gaia/shared/constants/channels";
import { BOT_PLATFORM_IDS } from "@gaia/shared/constants/platforms";
import { connectedAsLabel, readPlatformLink } from "@gaia/shared/settings";
import { useRouter } from "expo-router";
import { Text } from "@/components/card-kit/elements";
import { Picture } from "@/components/card-kit/media";
import { ThisPhoneGroup } from "@/features/notifications/components/ThisPhoneGroup";
import { QuietHoursGroup } from "@/features/settings/components/QuietHoursGroup";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import {
  SettingsError,
  SettingsSkeleton,
} from "@/features/settings/components/SettingsStates";
import { SettingsSwitchRow } from "@/features/settings/components/SettingsSwitchRow";
import { useChannelPreferences } from "@/features/settings/hooks/useChannelPreferences";
import { usePlatformLinks } from "@/features/settings/hooks/usePlatformLinks";

function channelIcon(channel: keyof typeof NOTIFICATION_CHANNEL_ICONS) {
  return (
    <Picture
      src={NOTIFICATION_CHANNEL_ICONS[channel]}
      alt={NOTIFICATION_CHANNEL_LABELS[channel]}
      width={34}
      height={34}
      className="size-[34px]"
    />
  );
}

export default function NotificationsRoute() {
  const router = useRouter();
  const channels = useChannelPreferences();
  const platforms = usePlatformLinks();
  const preferences = channels.data;
  const { links } = platforms;

  const renderChannels = () => {
    if (preferences && links)
      return (
        <SettingsGroup>
          <SettingsSwitchRow
            label={NOTIFICATION_CHANNEL_LABELS.email}
            icon={channelIcon("email")}
            testID="toggle-email"
            value={preferences.email}
            onChange={(enabled) =>
              channels.toggle({ channel: "email", enabled })
            }
          />
          {BOT_PLATFORM_IDS.map((platform) => {
            const { isLinked, linkedAs } = readPlatformLink(links, platform);
            return isLinked ? (
              <SettingsSwitchRow
                key={platform}
                label={NOTIFICATION_CHANNEL_LABELS[platform]}
                detail={connectedAsLabel(linkedAs)}
                icon={channelIcon(platform)}
                testID={`toggle-${platform}`}
                value={preferences[platform]}
                onChange={(enabled) =>
                  channels.toggle({ channel: platform, enabled })
                }
              />
            ) : (
              <SettingsRow
                key={platform}
                label={NOTIFICATION_CHANNEL_LABELS[platform]}
                icon={channelIcon(platform)}
                trailing={
                  <Text className="text-sm text-ink-faint">Not connected</Text>
                }
                pushes
                onPress={() => router.push("/settings/chat-apps")}
              />
            );
          })}
        </SettingsGroup>
      );
    if (channels.isError || platforms.isError)
      return (
        <SettingsError
          onRetry={() => {
            void channels.refetch();
            void platforms.refetch();
          }}
        />
      );
    return <SettingsSkeleton rows={6} />;
  };

  return (
    <SettingsScreen title="Notifications">
      <ThisPhoneGroup />
      {renderChannels()}
      <QuietHoursGroup />
    </SettingsScreen>
  );
}
