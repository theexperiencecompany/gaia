import type { Period } from "./usage";

const DAY_MS = 86_400_000;

/** Too close to either end of the window to be told apart from it. */
const PACE_SHOWN = { above: 2, below: 98 } as const;
/** Before this much of the window has passed, a projection is noise. */
const PROJECTABLE_FROM = 0.05;

/** The same day one month earlier, clamped to that month's length: the allowance
 * month runs billing day to billing day, so a Mar 31 reset opened on Feb 28. */
function oneMonthBefore(end: Date): number {
  const year =
    end.getUTCMonth() === 0 ? end.getUTCFullYear() - 1 : end.getUTCFullYear();
  const month = (end.getUTCMonth() + 11) % 12;
  const lastDay = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
  return Date.UTC(year, month, Math.min(end.getUTCDate(), lastDay));
}

/** Fraction (0-1) of the current window already elapsed, from its reset time. */
function elapsedFraction(resetIso: string, period: Period): number {
  const end = new Date(resetIso);
  const start = period === "day" ? end.getTime() - DAY_MS : oneMonthBefore(end);
  return Math.min(
    1,
    Math.max(0, (Date.now() - start) / (end.getTime() - start)),
  );
}

interface UsagePace {
  /** Where usage would be at an even burn rate, in percent. */
  pace: number;
  showPace: boolean;
  /** At the rate so far the allowance runs out before it resets. */
  willExceed: boolean;
}

/** How usage compares with an even burn through the window. */
export function usagePace(
  percent: number,
  resetIso: string | undefined,
  period: Period,
): UsagePace {
  const elapsed = resetIso ? elapsedFraction(resetIso, period) : 0;
  const pace = elapsed * 100;
  const projected = elapsed > PROJECTABLE_FROM ? percent / elapsed : percent;
  return {
    pace,
    showPace: !!resetIso && pace > PACE_SHOWN.above && pace < PACE_SHOWN.below,
    willExceed: !!resetIso && percent < 100 && projected >= 100,
  };
}
