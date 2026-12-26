"use client";

import { EMAIL_CHANNEL_DESCRIPTION } from "@gaia/shared";
import type { ChannelPlatform } from "@gaia/shared/types";
import { Switch } from "@heroui/react";
import { connectedAsLabel } from "@shared/settings";
import Image from "next/image";
import type { ReactNode } from "react";
import { LoadError } from "@/components/shared/LoadError";
import {
  NOTIFICATION_CHANNEL_ICONS,
  NOTIFICATION_CHANNEL_LABELS,
  NOTIFICATION_PLATFORMS,
  type NotificationChannel,
} from "@/features/notification/constants";
import {
  CHAT_CHANNEL_SELECT_LABEL,
  ChatChannelSelect,
} from "@/features/settings/components/ChatChannelSelect";
import { EmailTopicSettings } from "@/features/settings/components/EmailTopicSettings";
import { QuietHoursSettings } from "@/features/settings/components/QuietHoursSettings";
import { UnlinkedPlatformsRow } from "@/features/settings/components/UnlinkedPlatformsRow";
import { SettingsPage } from "@/features/settings/components/ui/SettingsPage";
import { SettingsRow } from "@/features/settings/components/ui/SettingsRow";
import { SettingsSection } from "@/features/settings/components/ui/SettingsSection";
import { useChannelPreferences } from "@/features/settings/hooks/useChannelPreferences";
import { useChatChannelSettings } from "@/features/settings/hooks/useChatChannelSettings";
import { usePlatformLinks } from "@/features/settings/hooks/usePlatformLinks";

export default function NotificationSettings() {
  const channels = useChannelPreferences();
  const {
    links,
    loadFailed: linksFailed,
    refetch: refetchLinks,
    isLinked,
    linkedAs,
  } = usePlatformLinks();
  const linkedPlatforms = NOTIFICATION_PLATFORMS.filter(isLinked);
  const unlinkedPlatforms = NOTIFICATION_PLATFORMS.filter(
    (platform) => !isLinked(platform),
  );
  const chatChannel = useChatChannelSettings(linkedPlatforms);
  const { placeOrder, saving, putFirst } = chatChannel;
  const channelPrefs = channels.preferences;

  if (channels.loadFailed || linksFailed || chatChannel.loadFailed) {
    return (
      <SettingsPage>
        <LoadError
          title="Couldn't load your notification settings"
          description="Your channels are unchanged. This page just couldn't reach them."
          onRetry={() => {
            if (channels.loadFailed) channels.refetch();
            if (linksFailed) refetchLinks();
            if (chatChannel.loadFailed) chatChannel.refetch();
          }}
        />
      </SettingsPage>
    );
  }

  const channelSwitch = (channel: ChannelPlatform) => (
    <Switch
      size="sm"
      isSelected={!!channelPrefs?.[channel]}
      onChange={(enabled) => channels.toggle(channel, enabled)}
      aria-label={`Enable ${NOTIFICATION_CHANNEL_LABELS[channel]} notifications`}
    >
      <Switch.Content>
        <Switch.Control>
          <Switch.Thumb />
        </Switch.Control>
      </Switch.Content>
    </Switch>
  );

  return (
    <SettingsPage>
      <QuietHoursSettings />
      {channelPrefs && links && placeOrder && (
        <SettingsSection
          title="Channels"
          description="Where GAIA reaches you. Chat apps are linked in Linked Accounts."
        >
          <ChannelRow channel="email" description={EMAIL_CHANNEL_DESCRIPTION}>
            {channelSwitch("email")}
          </ChannelRow>
          {placeOrder.map((place) =>
            place === "mobile" ? (
              <ChannelRow
                key={place}
                channel={place}
                description="On. Each phone has its own switch, in the GAIA app's settings."
              />
            ) : (
              <ChannelRow
                key={place}
                channel={place}
                description={connectedAsLabel(linkedAs(place))}
              >
                {channelSwitch(place)}
              </ChannelRow>
            ),
          )}
          <UnlinkedPlatformsRow platforms={unlinkedPlatforms} />
          {placeOrder.length > 1 && (
            <SettingsRow
              label={CHAT_CHANNEL_SELECT_LABEL}
              description="GAIA messages you in one place, never in all of them: this one."
            >
              <ChatChannelSelect
                placeOrder={placeOrder}
                saving={saving}
                putFirst={putFirst}
              />
            </SettingsRow>
          )}
        </SettingsSection>
      )}
      {channelPrefs?.email && <EmailTopicSettings />}
    </SettingsPage>
  );
}

interface ChannelRowProps {
  channel: NotificationChannel;
  description: string;
  children?: ReactNode;
}

function ChannelRow({
  channel,
  description,
  children,
}: Readonly<ChannelRowProps>) {
  const label = NOTIFICATION_CHANNEL_LABELS[channel];
  return (
    <SettingsRow
      label={label}
      description={description}
      icon={
        <Image
          src={NOTIFICATION_CHANNEL_ICONS[channel]}
          alt={label}
          width={36}
          height={36}
          className="rounded-xl"
        />
      }
    >
      {children}
    </SettingsRow>
  );
}
