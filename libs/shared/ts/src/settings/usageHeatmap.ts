import type { ActivityDay, UsageActivity } from "../types";
import { formatDateUTC } from "../utils/dateUtils";
import { formatCompactNumber } from "../utils/formatters";

const DAYS_A_WEEK = 7;
/** Fewer days than this make no picture. */
const DAYS_NEEDED = 14;

export interface HeatmapCell {
  date: string;
  /** Null for a day outside the range, which only pads its week. */
  count: number | null;
  /** "N actions · Mon, Jul 5"; empty for a padding day. */
  label: string;
}

/** The hover/aria line for one cell. Tokens only join it when there are any:
 *  a quiet day should not read "0 tokens", and days that predate token
 *  accounting have none to report. */
function cellLabel(
  date: string,
  day: ActivityDay | undefined,
  count: number | null,
): string {
  if (count === null) return "";
  const tokens = day?.tokens ?? 0;
  return [
    `${count} ${count === 1 ? "action" : "actions"}`,
    tokens > 0 ? `${formatCompactNumber(tokens)} tokens` : null,
    formatDateUTC(date, "weekday"),
  ]
    .filter(Boolean)
    .join(" · ");
}

/** The year as weeks of seven days, Sunday first, and its busiest day's count; no weeks when there is too little to show. */
export function heatmapWeeks({ days }: UsageActivity): {
  weeks: HeatmapCell[][];
  max: number;
} {
  if (days.length < DAYS_NEEDED) return { weeks: [], max: 1 };
  const byDate = new Map(days.map((d) => [d.date, d]));
  const first = new Date(`${days[0].date}T00:00:00Z`);
  const last = new Date(`${days.at(-1)?.date}T00:00:00Z`);
  const cursor = new Date(first);
  cursor.setUTCDate(cursor.getUTCDate() - cursor.getUTCDay());
  const weeks: HeatmapCell[][] = [];
  while (cursor <= last) {
    const week: HeatmapCell[] = [];
    for (let weekday = 0; weekday < DAYS_A_WEEK; weekday++) {
      const key = cursor.toISOString().slice(0, 10);
      const inRange = cursor >= first && cursor <= last;
      const day = inRange ? byDate.get(key) : undefined;
      const count = inRange ? (day?.count ?? 0) : null;
      week.push({ date: key, count, label: cellLabel(key, day, count) });
      cursor.setUTCDate(cursor.getUTCDate() + 1);
    }
    weeks.push(week);
  }
  return { weeks, max: Math.max(1, ...days.map((d) => d.count)) };
}

/** Fewer weeks than this and a month's name runs into the next one's on a phone. */
const NAMED_FROM_WEEKS = 4;

/** The month to write above a week: its name where a new one starts, unless the first is only its end. */
export function monthAbove(
  weeks: readonly HeatmapCell[][],
  index: number,
): string {
  const monthOf = (week: HeatmapCell[]) => week[0].date.slice(0, 7);
  const month = monthOf(weeks[index]);
  const isNew =
    index === 0
      ? weeks
          .slice(0, NAMED_FROM_WEEKS)
          .every((week) => monthOf(week) === month)
      : month !== monthOf(weeks[index - 1]);
  return isNew ? formatDateUTC(weeks[index][0].date, "month") : "";
}

/** How strong a day is drawn, 0 (nothing) to 4 (as busy as the busiest). */
export type HeatmapLevel = 0 | 1 | 2 | 3 | 4;

export const HEATMAP_LEVELS: readonly HeatmapLevel[] = [0, 1, 2, 3, 4];

export function heatmapLevel(count: number, max: number): HeatmapLevel {
  if (count === 0) return 0;
  const r = count / max;
  if (r < 0.25) return 1;
  if (r < 0.5) return 2;
  if (r < 0.75) return 3;
  return 4;
}

type Tier = NonNullable<UsageActivity["tier"]>;

/** How a badge is said: the share of users it stands for. */
export const ACTIVITY_TIER_LABELS: Record<Tier, string> = {
  diamond: "Top 0.1%",
  gold: "Top 1%",
  silver: "Top 10%",
  bronze: "Top 25%",
};

/**
 * What someone posts about their year. Someone with no badge gets no "top X%"
 * clause, and a zero-day streak drops its clause instead of boasting about it.
 */
export function activityShareText({
  tier,
  streak,
}: Pick<UsageActivity, "tier" | "streak">): string {
  const standing = tier
    ? `I'm in the ${ACTIVITY_TIER_LABELS[tier]} of GAIA users by activity`
    : "I'm building my streak on GAIA";
  const streakClause = streak > 0 ? `, a ${streak}-day streak.` : ".";
  return `${standing}${streakClause} Meet your proactive AI assistant.`;
}
