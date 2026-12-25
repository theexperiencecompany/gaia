import type { UsageActivity } from "../types";
import { formatDateUTC } from "../utils/dateUtils";

/** What a day is measured in: what GAIA did, or the tokens it took. */
export type UsageMetric = "actions" | "tokens";

export const USAGE_RANGES = [
  { key: "week", label: "Week", days: 7 },
  { key: "month", label: "Month", days: 30 },
  { key: "year", label: "Year", days: 365 },
] as const;

export type UsageRange = (typeof USAGE_RANGES)[number]["key"];

/** What each measure counts, for the note beside it. */
export const USAGE_METRIC_NOTES: Record<UsageMetric, string> = {
  tokens:
    "Tokens charged to you each day. Background work (memory, onboarding) is billed separately and not counted here.",
  actions: "Everything GAIA did for you each day: messages and tool calls.",
};

export interface UsageDayRow {
  key: string;
  label: string;
  actions: number;
  input: number;
  output: number;
  /** Part of the input. */
  cached: number;
  /** Part of the output. */
  reasoning: number;
  tokens: number;
}

/**
 * The days of a range, oldest first. Both series come from the daily rollup, the
 * only per-day store that reaches back a year: the usage snapshots are a short
 * rolling window, so a "year" built from them was mostly zeros.
 */
export function usageDayRows(
  activity: UsageActivity,
  range: UsageRange,
): UsageDayRow[] {
  const { days } = USAGE_RANGES.find(({ key }) => key === range) ?? {
    days: 30,
  };
  return activity.days.slice(-days).map((d) => ({
    key: d.date,
    label: formatDateUTC(d.date, "short"),
    actions: d.count,
    input: d.input_tokens,
    output: d.output_tokens,
    cached: d.cached_tokens,
    reasoning: d.reasoning_tokens,
    tokens: d.tokens,
  }));
}
