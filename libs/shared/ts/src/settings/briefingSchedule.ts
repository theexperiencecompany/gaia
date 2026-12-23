import type {
  BriefingScheduleState,
  BriefingScheduleUpdate,
  DailyBriefDays,
  DailyBriefSettings,
  WeeklyBriefSettings,
} from "../api/generated";
import { formatClockTime, formatDate } from "../utils/dateUtils";
import type { BriefFreeDelivery } from "../workflows";
import { type BriefsOffBlock, readBriefsOffBlock } from "./briefsOffBlock";
import type { SettingsCache } from "./ports";
import { settingsKeys } from "./queries";

export const DAILY_BRIEF_DAYS: { days: DailyBriefDays; label: string }[] = [
  { days: "every_day", label: "Every day" },
  { days: "weekdays", label: "Weekdays" },
];

/** The app's calls for how often briefs come. */
export interface BriefingScheduleApi {
  fetchSchedule: () => Promise<BriefingScheduleState>;
  updateSchedule: (
    update: BriefingScheduleUpdate,
  ) => Promise<BriefingScheduleState>;
}

/** A change to one or both kinds of brief; whatever is left out stays as stored. */
export interface ScheduleChange {
  daily?: Partial<DailyBriefSettings>;
  weekly?: Partial<WeeklyBriefSettings>;
}

export interface ScheduleSave {
  next: BriefingScheduleState;
  deliveries?: Record<string, BriefFreeDelivery>;
}

export const BRIEFS_OFF: ScheduleChange = {
  daily: { enabled: false },
  weekly: { enabled: false },
};

export const withScheduleChange = (
  schedule: BriefingScheduleState,
  change: ScheduleChange,
): BriefingScheduleState => ({
  ...schedule,
  daily: { ...schedule.daily, ...change.daily },
  weekly: { ...schedule.weekly, ...change.weekly },
});

const settingsOf = ({ daily, weekly }: BriefingScheduleState) =>
  JSON.stringify([daily, weekly]);

/** Whether a change would store anything new. */
export const isScheduleChanged = (
  next: BriefingScheduleState,
  stored: BriefingScheduleState,
): boolean => settingsOf(next) !== settingsOf(stored);

/** When the daily brief comes: past quiet hours when they hold it, and the next one's day. */
export function dailyBriefNote({
  daily,
  daily_brief_lands_at: lands,
  next_daily_brief_at: next,
}: BriefingScheduleState): string {
  const isHeld = lands !== null && Number(lands.split(":")[0]) !== daily.hour;
  return [
    isHeld && `Lands at ${formatClockTime(lands)}, when your quiet hours end.`,
    next && `Next one ${formatDate(next, "dayTime")}.`,
  ]
    .filter(Boolean)
    .join(" ");
}

interface SchedulePorts {
  api: Pick<BriefingScheduleApi, "updateSchedule">;
  cache: SettingsCache;
  onError: (message: string) => void;
  /** Turning the last brief off is refused while workflows deliver to it; null once a save goes through. */
  onBlock: (block: BriefsOffBlock | null) => void;
}

/** Briefs are saved whole on every change, shown at once and put back if the save fails. */
export function briefingScheduleMutation({
  api,
  cache,
  onError,
  onBlock,
}: SchedulePorts) {
  const queryKey = settingsKeys.briefingSchedule;
  return {
    mutationFn: ({ next, deliveries }: ScheduleSave) =>
      api.updateSchedule({
        daily: next.daily,
        weekly: next.weekly,
        workflow_deliveries: deliveries,
      }),
    onMutate: async ({ next }: ScheduleSave) => {
      await cache.cancelQueries({ queryKey });
      const previous = cache.getQueryData(queryKey);
      cache.setQueryData(queryKey, next);
      return { previous };
    },
    onSuccess: (stored: BriefingScheduleState) => {
      cache.setQueryData(queryKey, stored);
      onBlock(null);
    },
    onError: (
      error: unknown,
      _save: ScheduleSave,
      context: { previous: unknown } | undefined,
    ) => {
      cache.setQueryData(queryKey, context?.previous);
      const block = readBriefsOffBlock(error);
      if (block) onBlock(block);
      else onError("Couldn't save your briefing schedule.");
    },
  };
}
