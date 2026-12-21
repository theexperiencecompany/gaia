"use client";

import type {
  BriefingScheduleState,
  DailyBriefDays,
} from "@gaia/shared/api/generated";
import {
  ListBox,
  Select,
  Switch,
  ToggleButton,
  ToggleButtonGroup,
} from "@heroui/react";
import { formatClockTime, formatDate, formatHour } from "@shared/utils";
import type { ReactNode } from "react";
import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { GaiaListBoxItem } from "@/components/shared/GaiaListBoxItem";
import { GaiaSelectValue } from "@/components/shared/GaiaSelectValue";
import { LoadError } from "@/components/shared/LoadError";
import { quietHoursLanding } from "@/features/briefing";
import { NOTIFICATION_PLATFORMS } from "@/features/notification/constants";
import { paywallCopyFor } from "@/features/pricing/constants";
import { useIsPaid } from "@/features/pricing/hooks/useIsPaid";
import {
  BriefChannelChips,
  type BriefChatTarget,
} from "@/features/settings/components/BriefChannelChips";
import { BriefsOffBlockedModal } from "@/features/settings/components/BriefsOffBlockedModal";
import { ChatChannelSelect } from "@/features/settings/components/ChatChannelSelect";
import { SettingsRow } from "@/features/settings/components/ui/SettingsRow";
import { SettingsSection } from "@/features/settings/components/ui/SettingsSection";
import {
  type ScheduleChange,
  useBriefingScheduleSettings,
} from "@/features/settings/hooks/useBriefingScheduleSettings";
import { useChatChannelSettings } from "@/features/settings/hooks/useChatChannelSettings";
import { usePlatformLinks } from "@/features/settings/hooks/usePlatformLinks";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";

const HOURS = Array.from({ length: 24 }, (_, hour) => hour);

const DAYS: { days: DailyBriefDays; label: string }[] = [
  { days: "every_day", label: "Every day" },
  { days: "weekdays", label: "Weekdays" },
];

const DAILY_LABEL = "Daily brief";
const WEEKLY_LABEL = "Weekly digest";

interface BriefKindProps {
  schedule: BriefingScheduleState;
  chat: BriefChatTarget;
  saving: boolean;
  update: (change: ScheduleChange) => void;
}

/** One kind of brief: its name, its on switch, and the choices it opens while on. */
function BriefKind({
  label,
  description,
  enabled,
  isDisabled,
  onEnabledChange,
  children,
}: {
  label: string;
  description: string;
  enabled: boolean;
  isDisabled: boolean;
  onEnabledChange: (enabled: boolean) => void;
  children: ReactNode;
}) {
  return (
    <fieldset aria-label={label} className="min-w-0">
      <SettingsRow label={label} description={description}>
        <Switch
          size="sm"
          aria-label={label}
          isSelected={enabled}
          isDisabled={isDisabled}
          onChange={onEnabledChange}
        >
          <Switch.Content>
            <Switch.Control>
              <Switch.Thumb />
            </Switch.Control>
          </Switch.Content>
        </Switch>
      </SettingsRow>
      {enabled && (
        <div className="-mt-1 flex flex-col gap-2.5 px-4 pb-4">{children}</div>
      )}
    </fieldset>
  );
}

/** One labelled choice inside an open brief kind. */
function BriefChoice({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <div className="flex min-h-8 items-center justify-between gap-4">
      <p className="text-xs text-zinc-500">{label}</p>
      {children}
    </div>
  );
}

function DailyBrief({ schedule, chat, saving, update }: BriefKindProps) {
  const { daily } = schedule;
  const landsAt = quietHoursLanding(schedule);
  const note = [
    landsAt === null
      ? null
      : `Lands at ${formatClockTime(landsAt)}, when your quiet hours end.`,
    schedule.next_daily_brief_at
      ? `Next one ${formatDate(schedule.next_daily_brief_at, "dayTime")}.`
      : null,
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <BriefKind
      label={DAILY_LABEL}
      description="Your day ahead, at the hour you choose."
      enabled={daily.enabled}
      isDisabled={saving}
      onEnabledChange={(enabled) => update({ daily: { enabled } })}
    >
      <BriefChoice label="Days">
        <ToggleButtonGroup
          aria-label="Daily brief days"
          size="sm"
          selectionMode="single"
          disallowEmptySelection
          selectedKeys={[daily.days]}
          isDisabled={saving}
          onSelectionChange={(keys) => {
            const match = DAYS.find(({ days }) => keys.has(days));
            if (match) update({ daily: { days: match.days } });
          }}
        >
          {DAYS.map(({ days, label }) => (
            <ToggleButton key={days} id={days}>
              {label}
            </ToggleButton>
          ))}
        </ToggleButtonGroup>
      </BriefChoice>
      <BriefChoice label="Time">
        <Select
          className={inputVariants({ size: "sm", className: "w-32" })}
          aria-label="Daily brief hour"
          value={String(daily.hour)}
          isDisabled={saving}
          onChange={(key) => {
            if (key != null) update({ daily: { hour: Number(key) } });
          }}
        >
          <Select.Trigger>
            <GaiaSelectValue />
            <Select.Indicator />
          </Select.Trigger>
          <Select.Popover>
            <ListBox>
              {HOURS.map((hour) => (
                <GaiaListBoxItem
                  key={hour}
                  id={String(hour)}
                  textValue={formatHour(hour)}
                />
              ))}
            </ListBox>
          </Select.Popover>
        </Select>
      </BriefChoice>
      <BriefChoice label="Also send to">
        <BriefChannelChips
          kind={DAILY_LABEL}
          channels={daily.channels}
          chat={chat}
          isDisabled={saving}
          onChange={(channels) => update({ daily: { channels } })}
        />
      </BriefChoice>
      {note && <p className="text-xs text-zinc-500">{note}</p>}
    </BriefKind>
  );
}

function WeeklyDigest({ schedule, chat, saving, update }: BriefKindProps) {
  const { weekly } = schedule;
  return (
    <BriefKind
      label={WEEKLY_LABEL}
      description="Your week in review, every Sunday evening."
      enabled={weekly.enabled}
      isDisabled={saving}
      onEnabledChange={(enabled) => update({ weekly: { enabled } })}
    >
      <BriefChoice label="Also send to">
        <BriefChannelChips
          kind={WEEKLY_LABEL}
          channels={weekly.channels}
          chat={chat}
          isDisabled={saving}
          onChange={(channels) => update({ weekly: { channels } })}
        />
      </BriefChoice>
    </BriefKind>
  );
}

/** The chat app briefs go to, and the choice of it when several are linked. */
function useBriefChat() {
  const { isLinked } = usePlatformLinks();
  const chatChannel = useChatChannelSettings(
    NOTIFICATION_PLATFORMS.filter(isLinked),
  );
  const { linkedOrder } = chatChannel;
  let target: BriefChatTarget = null;
  if (linkedOrder && linkedOrder.length === 1) target = linkedOrder[0];
  else if (linkedOrder && linkedOrder.length > 1) target = "several";
  return { target, ...chatChannel };
}

/**
 * "Briefs": the daily brief and the weekly digest, each switched on its own,
 * with its own days, hour and channels. Every brief also waits in GAIA.
 */
export function BriefingScheduleSettings() {
  const {
    schedule,
    loadFailed,
    refetch,
    saving,
    update,
    briefsOffBlock,
    turnOff,
    keepBriefs,
  } = useBriefingScheduleSettings();
  const chat = useBriefChat();
  const { hasEverSubscribed } = useIsPaid();
  const openUpgradeModal = useUpgradeModalStore((s) => s.openModal);

  return (
    <SettingsSection
      title="Briefs"
      description="Every brief waits for you in GAIA. Quiet hours hold the rest until they end."
    >
      {loadFailed && (
        <LoadError
          layout="inline"
          className="px-4 py-3.5"
          title="Couldn't load your briefing schedule."
          onRetry={refetch}
        />
      )}
      {schedule?.paused_for_plan && (
        <SettingsRow
          label="Your briefs are paused"
          description="Briefs on a schedule are part of GAIA Pro, so none are sent on the free plan."
        >
          <GaiaButton
            size="sm"
            variant="primary"
            className="font-medium"
            onPress={() =>
              openUpgradeModal(undefined, {
                dismissible: true,
                source: "settings_briefings",
              })
            }
          >
            {paywallCopyFor(hasEverSubscribed).cta}
          </GaiaButton>
        </SettingsRow>
      )}
      {schedule && (
        <>
          <DailyBrief
            schedule={schedule}
            chat={chat.target}
            saving={saving}
            update={update}
          />
          <WeeklyDigest
            schedule={schedule}
            chat={chat.target}
            saving={saving}
            update={update}
          />
        </>
      )}
      {chat.target === "several" && chat.linkedOrder && (
        <SettingsRow
          label="Chat app"
          description="Briefs go to the chat app you used lately, otherwise this one."
        >
          <ChatChannelSelect
            linkedOrder={chat.linkedOrder}
            saving={chat.saving}
            putFirst={chat.putFirst}
          />
        </SettingsRow>
      )}
      <BriefsOffBlockedModal
        block={briefsOffBlock}
        saving={saving}
        onTurnOff={turnOff}
        onCancel={keepBriefs}
      />
    </SettingsSection>
  );
}
