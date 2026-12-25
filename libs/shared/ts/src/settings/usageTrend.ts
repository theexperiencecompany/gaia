import type { UsageHistoryEntry } from "../api/generated";
import type { UsageSummary } from "../types";
import { formatDateUTC } from "../utils/dateUtils";

interface MonthWindow {
  curMonth: number;
  curYear: number;
  daysInMonth: number;
  name: string;
}

/** Resolve the month a reset timestamp closes (reset = first of NEXT month). */
function currentMonthWindow(resetIso: string): MonthWindow {
  const end = new Date(resetIso);
  const curMonth = (end.getUTCMonth() + 11) % 12;
  const curYear =
    curMonth === 11 ? end.getUTCFullYear() - 1 : end.getUTCFullYear();
  const daysInMonth = new Date(
    Date.UTC(end.getUTCFullYear(), end.getUTCMonth(), 0),
  ).getUTCDate();
  return {
    curMonth,
    curYear,
    daysInMonth,
    name: formatDateUTC(new Date(Date.UTC(curYear, curMonth, 1)), "month"),
  };
}

/** True when a snapshot instant falls inside the resolved month window. */
function isInWindow(date: Date, window: MonthWindow): boolean {
  return (
    date.getUTCMonth() === window.curMonth &&
    date.getUTCFullYear() === window.curYear
  );
}

/** The history oldest first, as the charts read it; the server answers newest first. */
export const oldestFirst = (
  history: readonly UsageHistoryEntry[],
): UsageHistoryEntry[] =>
  [...history].sort((a, b) => a.date.localeCompare(b.date));

interface MonthEngagement {
  dailyAvg: number;
  activeDays: number;
  elapsedDays: number;
}

/**
 * This month's messages a day and days used, from the daily history. Chat is
 * priced by cost, so this averages plain activity, not a share of a count limit.
 */
export function monthEngagement(
  history: readonly UsageHistoryEntry[],
  { features, primary_feature: primary }: UsageSummary,
): MonthEngagement {
  // A calendar fact, never zero: a fresh user must not read "0 of 0 days".
  const elapsedDays = new Date().getUTCDate();
  const empty = { dailyAvg: 0, activeDays: 0, elapsedDays };
  const resetIso = features[primary]?.periods.month?.reset_time;
  if (!history.length || !resetIso) return empty;
  const window = currentMonthWindow(resetIso);
  const byDom = new Map<number, number>();
  for (const e of history) {
    const d = new Date(e.date);
    if (!isInWindow(d, window)) continue;
    // Only set when the snapshot actually carries a day period: an entry
    // without one must not clobber a real earlier value with 0.
    const day = e.features[primary]?.periods?.day;
    if (day?.used !== undefined) byDom.set(d.getUTCDate(), day.used);
  }
  if (!byDom.size) return empty;
  let total = 0;
  let activeDays = 0;
  for (const used of byDom.values()) {
    total += used;
    if (used > 0) activeDays += 1;
  }
  return {
    dailyAvg: Math.round(total / Math.max(1, elapsedDays)),
    activeDays,
    elapsedDays,
  };
}

/** Latest cumulative month counter per calendar day. Snapshots are HOURLY, so
 * summing per-entry values would overcount an active day by up to 24x;
 * ascending order means the last entry per day is the day's final count. */
function cumulativeByDay(
  history: readonly UsageHistoryEntry[],
  window: MonthWindow,
  primary: string,
): Map<number, number> {
  const byDom = new Map<number, number>();
  for (const e of history) {
    const d = new Date(e.date);
    if (!isInWindow(d, window)) continue;
    const used = e.features[primary]?.periods?.month?.used;
    if (used !== undefined) byDom.set(d.getUTCDate(), used);
  }
  return byDom;
}

/** One day of the month: what was sent by then, or where the pace leads. */
export interface TrendPoint {
  dom: number;
  actual: number | null;
  projected: number | null;
}

/** Chart rows + projection. Simple average pace (total / days elapsed); the
 * projection CONTINUES from today's cumulative and never restarts from zero.
 * Plots raw message counts: chat has no meaningful monthly count cap, so a
 * "% of allowance" trend would be meaningless. The run-out projection stays
 * inert unless a real, reachable cap is passed. */
function buildTrendSeries(
  byDom: Map<number, number>,
  daysInMonth: number,
  limit: number,
) {
  const rows: TrendPoint[] = [...byDom.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([dom, used]) => ({ dom, actual: used, projected: null }));
  const cap = limit;
  const last = rows.at(-1);
  const cum = last?.actual ?? 0;
  const lastDom = last?.dom ?? 0;
  const perDay = cum / Math.max(1, lastDom);
  if (last) last.projected = cum; // bridge the two series visually
  let runOutDom: number | null = null;
  for (let dom = lastDom + 1; dom <= daysInMonth; dom++) {
    const proj = Math.round((cum + perDay * (dom - lastDom)) * 10) / 10;
    rows.push({ dom, actual: null, projected: proj });
    if (runOutDom === null && limit > 0 && proj >= cap) runOutDom = dom;
  }
  // Anchor the y-scale to the cap only when it's in reach this month; scaled to
  // a far-off one, the curve is a flat line pinned to the bottom.
  const projectedEnd = cum + perDay * (daysInMonth - lastDom);
  const showLimit = limit > 0 && projectedEnd >= cap * 0.5;
  const yMax = showLimit
    ? Math.round(cap * 1.18)
    : Math.max(10, Math.round(Math.max(cum, projectedEnd) * 1.12));
  return {
    rows,
    runOutDom,
    daysLeft: runOutDom === null ? 0 : runOutDom - lastDom,
    showLimit,
    yMax,
  };
}

export interface MonthTrend {
  rows: TrendPoint[];
  monthName: string;
  /** The day of the month the limit is reached at this pace. */
  runOutDom: number | null;
  daysLeft: number;
  limit: number;
  showLimit: boolean;
  yMax: number;
  /** Nothing used this month, so nothing to plot and nothing to project. */
  isEmpty: boolean;
}

/** This month's running total of messages and where it is heading; null when the server names no month. */
export function monthTrend(
  history: readonly UsageHistoryEntry[],
  { features, primary_feature: primary }: UsageSummary,
): MonthTrend | null {
  const month = features[primary]?.periods.month;
  if (!month?.reset_time) return null;
  const window = currentMonthWindow(month.reset_time);
  const byDom = cumulativeByDay(history, window, primary);
  // Today's point is the LIVE counter, so it never disagrees with the allowance.
  // A counter that reads lower than history (eviction, reset) keeps the
  // historical max: the series must never decrease.
  byDom.set(
    new Date().getUTCDate(),
    Math.max(month.used, 0, ...byDom.values()),
  );
  const series = buildTrendSeries(byDom, window.daysInMonth, month.limit);
  return {
    ...series,
    monthName: window.name,
    limit: month.limit,
    isEmpty: series.rows.every((r) => !r.actual && !r.projected),
  };
}
