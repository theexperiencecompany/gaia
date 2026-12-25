import type { BriefChannel } from "@gaia/shared/api/generated";
import {
  NOTIFICATION_CHANNEL_ICONS,
  NOTIFICATION_CHANNEL_LABELS,
} from "@gaia/shared/constants/channels";
import { BOT_PLATFORM_IDS } from "@gaia/shared/constants/platforms";
import {
  DAILY_BRIEF_DAYS,
  dailyBriefNote,
  readPlatformLink,
} from "@gaia/shared/settings";
import { formatHour } from "@gaia/shared/utils";
import { useRouter } from "expo-router";
import { useState } from "react";
import { Text } from "@/components/card-kit/elements";
import { Picture } from "@/components/card-kit/media";
import { MessageMultiple01Icon } from "@/components/icons";
import { BriefsOffSheet } from "@/features/settings/components/BriefsOffSheet";
import { ChoiceSheet } from "@/features/settings/components/ChoiceSheet";
import { HourSheet } from "@/features/settings/components/HourSheet";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import {
  SettingsError,
  SettingsSkeleton,
} from "@/features/settings/components/SettingsStates";
import { SettingsSwitchRow } from "@/features/settings/components/SettingsSwitchRow";
import { useBriefingSchedule } from "@/features/settings/hooks/useBriefingSchedule";
import { usePlatformLinks } from "@/features/settings/hooks/usePlatformLinks";

const CHANNEL_ORDER: readonly BriefChannel[] = ["email", "chat"];
const ICON_CLASS = "size-7";

interface ChannelRowsProps {
  channels: readonly BriefChannel[];
  onChange: (channels: BriefChannel[]) => void;
}

/** Where a brief goes besides GAIA: email, and the linked chat app. */
function ChannelRows({ channels, onChange }: ChannelRowsProps) {
  const router = useRouter();
  const { links } = usePlatformLinks();
  const linked = BOT_PLATFORM_IDS.filter(
    (platform) => links && readPlatformLink(links, platform).isLinked,
  );
  const only = linked.length === 1 ? linked[0] : null;
  const set = (channel: BriefChannel, isOn: boolean) =>
    onChange(
      CHANNEL_ORDER.filter((each) =>
        each === channel ? isOn : channels.includes(each),
      ),
    );
  return (
    <>
      <SettingsSwitchRow
        label={`Also by ${NOTIFICATION_CHANNEL_LABELS.email.toLowerCase()}`}
        icon={
          <Picture
            src={NOTIFICATION_CHANNEL_ICONS.email}
            alt=""
            width={28}
            height={28}
            className={ICON_CLASS}
          />
        }
        value={channels.includes("email")}
        onChange={(isOn) => set("email", isOn)}
      />
      {linked.length > 0 ? (
        <SettingsSwitchRow
          label={`Also on ${only ? NOTIFICATION_CHANNEL_LABELS[only] : "your chat app"}`}
          icon={
            only ? (
              <Picture
                src={NOTIFICATION_CHANNEL_ICONS[only]}
                alt=""
                width={28}
                height={28}
                className={ICON_CLASS}
              />
            ) : (
              <MessageMultiple01Icon size={24} className="text-ink-body" />
            )
          }
          value={channels.includes("chat")}
          onChange={(isOn) => set("chat", isOn)}
        />
      ) : (
        <SettingsRow
          label="Link a chat app"
          icon={<MessageMultiple01Icon size={24} className="text-ink-body" />}
          pushes
          onPress={() => router.push("/settings/chat-apps")}
        />
      )}
    </>
  );
}

export default function BriefingsRoute() {
  const {
    schedule,
    isError,
    refetch,
    isSaving,
    update,
    block,
    keepBriefs,
    turnOff,
  } = useBriefingSchedule();
  const [editing, setEditing] = useState<"days" | "hour" | null>(null);
  const close = () => setEditing(null);

  if (!schedule)
    return (
      <SettingsScreen title="Briefings">
        {isError ? (
          <SettingsError onRetry={() => void refetch()} />
        ) : (
          <SettingsSkeleton rows={6} />
        )}
      </SettingsScreen>
    );

  const { daily, weekly } = schedule;
  return (
    <SettingsScreen title="Briefings">
      {schedule.paused_for_plan && (
        <SettingsGroup>
          <SettingsRow
            label="Your briefs are paused"
            detail="Briefs on a schedule are part of GAIA Pro, so none are sent on the free plan."
          />
        </SettingsGroup>
      )}
      <SettingsGroup
        footer={
          (daily.enabled && dailyBriefNote(schedule)) ||
          "Your day ahead, at the hour you choose."
        }
      >
        <SettingsSwitchRow
          label="Daily brief"
          testID="toggle-daily-brief"
          value={daily.enabled}
          onChange={(enabled) => update({ daily: { enabled } })}
        />
        {daily.enabled && (
          <>
            <SettingsRow
              label="Days"
              trailing={
                <Text className="text-ink-muted">
                  {DAILY_BRIEF_DAYS.find(({ days }) => days === daily.days)
                    ?.label ?? ""}
                </Text>
              }
              onPress={() => setEditing("days")}
            />
            <SettingsRow
              label="Time"
              trailing={
                <Text className="text-ink-muted">{formatHour(daily.hour)}</Text>
              }
              onPress={() => setEditing("hour")}
            />
            <ChannelRows
              channels={daily.channels}
              onChange={(channels) => update({ daily: { channels } })}
            />
          </>
        )}
      </SettingsGroup>
      <SettingsGroup footer="Your week in review, every Sunday evening. Every brief also waits for you in GAIA.">
        <SettingsSwitchRow
          label="Weekly digest"
          testID="toggle-weekly-digest"
          value={weekly.enabled}
          onChange={(enabled) => update({ weekly: { enabled } })}
        />
        {weekly.enabled && (
          <ChannelRows
            channels={weekly.channels}
            onChange={(channels) => update({ weekly: { channels } })}
          />
        )}
      </SettingsGroup>
      <ChoiceSheet
        title="Days"
        isOpen={editing === "days"}
        choices={DAILY_BRIEF_DAYS.map(({ days, label }) => ({
          value: days,
          label,
        }))}
        selected={daily.days}
        onSelect={(days) => update({ daily: { days } })}
        onClose={close}
      />
      <HourSheet
        title="Time"
        isOpen={editing === "hour"}
        selected={daily.hour}
        onSelect={(hour) => update({ daily: { hour } })}
        onClose={close}
      />
      <BriefsOffSheet
        block={block}
        isSaving={isSaving}
        onTurnOff={turnOff}
        onClose={keepBriefs}
      />
    </SettingsScreen>
  );
}
