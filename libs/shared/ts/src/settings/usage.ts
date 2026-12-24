import { USAGE_WARN_THRESHOLD } from "../constants/usage";
import type { FeatureUsage, UsageSummary } from "../types";
import { formatDate, formatTime } from "../utils/dateUtils";

export type Period = "day" | "month";

export interface HeroStatus {
  headline: string;
  /** What the number means for the user right now, always with when it resets. */
  detail: string;
}

function resetPhrase(win: Period, resetIso: string): string {
  return win === "day"
    ? `at ${formatTime(resetIso)}`
    : formatDate(resetIso, "short");
}

/**
 * Copy for the usage hero, by window and how full it is.
 *
 * Both windows bind the same way: at 100% chat, workflows and tracked todos
 * pause until the window resets, so the copy names that moment up front.
 */
export function heroStatus(
  win: Period,
  percent: number,
  resetIso: string | undefined,
): HeroStatus {
  const allowance = win === "day" ? "daily allowance" : "monthly allowance";
  if (!resetIso) {
    return { headline: `of your ${allowance} used`, detail: "" };
  }
  const when = resetPhrase(win, resetIso);
  if (win === "month") {
    if (percent >= 100) {
      return {
        headline: `Paused until ${when}`,
        detail: `You've used this month's allowance. Chat, workflows and tracked todos resume ${when}, when it resets.`,
      };
    }
    if (percent >= USAGE_WARN_THRESHOLD) {
      return {
        headline: `of your ${allowance} used`,
        detail: `At 100%, chat, workflows and tracked todos pause until ${when}.`,
      };
    }
    return { headline: `of your ${allowance} used`, detail: `Resets ${when}` };
  }
  if (percent >= 100) {
    return {
      headline: "Today's limit reached",
      detail: `Chat and workflow runs pause until ${when}. Your conversations, workflows and settings are untouched.`,
    };
  }
  if (percent >= USAGE_WARN_THRESHOLD) {
    return {
      headline: `of your ${allowance} used`,
      detail: `At 100%, chat and workflow runs pause until ${when}.`,
    };
  }
  return { headline: `of your ${allowance} used`, detail: `Resets ${when}` };
}

/**
 * How full a window is, by the rolling cost budget: the one wall every plan is
 * measured against. Free has only a daily budget.
 */
export function allowanceWindow(
  { budget }: UsageSummary,
  win: Period,
): { percent: number; resetIso: string | undefined } {
  const window = win === "day" ? budget?.daily : budget?.monthly;
  return { percent: window?.percentage ?? 0, resetIso: window?.reset_time };
}

export interface ToolUsageRow {
  key: string;
  feature: FeatureUsage;
  usage: NonNullable<FeatureUsage["periods"][Period]>;
}

const fullest = ({ periods }: FeatureUsage) =>
  Math.max(periods.day?.percentage ?? 0, periods.month?.percentage ?? 0);

/**
 * Every tool with a limit in the window, the fullest first by either window, so
 * switching between them moves the bars and never the rows. Chat leads the page.
 */
export function toolUsageRows(
  { features, primary_feature }: UsageSummary,
  win: Period,
): ToolUsageRow[] {
  return Object.entries(features)
    .flatMap(([key, feature]) => {
      const usage = feature.periods[win];
      return key !== primary_feature && usage && usage.limit > 0
        ? [{ key, feature, usage }]
        : [];
    })
    .sort(
      (a, b) =>
        fullest(b.feature) - fullest(a.feature) ||
        a.feature.title.localeCompare(b.feature.title),
    );
}
