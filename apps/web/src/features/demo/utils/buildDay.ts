import type { OnboardingNeed } from "@shared/api/generated";
import type { ChatMessageItem } from "@/features/landing/components/iphone/ChatDemo";
import {
  DAY_MOMENTS,
  DAY_OPENER,
  type DayMoment,
  HOURS_PER_WORK_WEEK,
  WORKING_WEEKS_PER_YEAR,
} from "../constants/dayMoments";

export interface PlayedMoment extends DayMoment {
  need: OnboardingNeed;
  /** Index of this moment's first message (its time divider) in the thread. */
  startsAt: number;
}

export interface DemoDay {
  moments: PlayedMoment[];
  messages: ChatMessageItem[];
  weeklyMinutes: number;
}

/** "07:45" as a phone clock shows it: "7:45 AM". */
export function clockLabel(time: string): string {
  const [hours, minutes] = time.split(":").map(Number);
  const suffix = hours < 12 ? "AM" : "PM";
  return `${hours % 12 || 12}:${String(minutes).padStart(2, "0")} ${suffix}`;
}

/** The picked pains as one chat day in clock order, opened by the briefing. */
export function buildDay(needs: readonly OnboardingNeed[]): DemoDay {
  const shown = needs.includes(DAY_OPENER) ? needs : [DAY_OPENER, ...needs];
  const ordered = shown
    .map((need) => ({ need, ...DAY_MOMENTS[need] }))
    .sort((a, b) => a.time.localeCompare(b.time));

  const messages: ChatMessageItem[] = [];
  const moments: PlayedMoment[] = [];
  for (const moment of ordered) {
    moments.push({ ...moment, startsAt: messages.length });
    messages.push({
      id: `${moment.need}-at`,
      divider: clockLabel(moment.time),
    });
    moment.lines.forEach(([from, text], index) => {
      messages.push({
        id: `${moment.need}-${index}`,
        from,
        text,
        ...(from === "me" ? { status: "read" as const } : {}),
      });
    });
  }

  return {
    moments,
    messages,
    weeklyMinutes: moments.reduce((sum, m) => sum + m.minutesPerWeek, 0),
  };
}

/** Minutes saved by the moments the replay has reached. */
export function minutesReached(
  moments: readonly PlayedMoment[],
  revealed: number,
): number {
  return moments
    .filter((m) => revealed > m.startsAt)
    .reduce((sum, m) => sum + m.minutesPerWeek, 0);
}

export function yearlyHours(weeklyMinutes: number): number {
  return Math.round((weeklyMinutes * WORKING_WEEKS_PER_YEAR) / 60);
}

/** The yearly hours as full 40-hour work weeks. */
export function yearlyWorkWeeks(weeklyMinutes: number): number {
  return Math.round(yearlyHours(weeklyMinutes) / HOURS_PER_WORK_WEEK);
}

/** "7h" / "45m": the compact form beside each moment. */
export function formatShort(minutes: number): string {
  return minutes < 60
    ? `${minutes}m`
    : `${Math.round((minutes / 60) * 2) / 2}h`;
}

/** "3.5 hours" / "45 minutes": weekly figures under an hour stay in minutes. */
export function formatWeekly(weeklyMinutes: number): string {
  if (weeklyMinutes < 60) return `${weeklyMinutes} minutes`;
  const hours = Math.round((weeklyMinutes / 60) * 2) / 2;
  return `${hours} ${hours === 1 ? "hour" : "hours"}`;
}
