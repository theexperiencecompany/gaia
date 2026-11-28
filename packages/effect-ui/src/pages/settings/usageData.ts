import { Schema } from "effect";

import { CHART_COLORS } from "./usageCharts";

/**
 * The usage page's data, without any UI: the schemas its three endpoints
 * return and every derivation React computes from them.
 *
 * The formulas are copied from `UsageSettings.tsx`, `usage/UsageView.tsx`,
 * `usage/DayByDay.tsx`, `usage/UsageHeatmap.tsx`, `usage/severityColor.ts` and
 * `usage/tokenScale.ts` so the ported page paints the same numbers.
 */

/** `@shared/constants/usage`; the two platforms share these. */
export const USAGE_WARN_THRESHOLD = 75;
export const USAGE_DANGER_THRESHOLD = 100;

export const FeaturePeriod = Schema.Struct({
  used: Schema.Number,
  limit: Schema.Number,
  percentage: Schema.Number,
  remaining: Schema.Number,
  reset_time: Schema.String,
});

export type FeaturePeriod = typeof FeaturePeriod.Type;

export const FeatureUsage = Schema.Struct({
  title: Schema.String,
  description: Schema.String,
  upgrade: Schema.optionalKey(
    Schema.Struct({ day: Schema.Number, month: Schema.Number }),
  ),
  periods: Schema.Record(Schema.String, FeaturePeriod),
});

export type FeatureUsage = typeof FeatureUsage.Type;

export const BudgetWindow = Schema.Struct({
  percentage: Schema.Number,
  reset_time: Schema.String,
});

export const UsageSummary = Schema.Struct({
  user_id: Schema.String,
  plan_type: Schema.String,
  primary_feature: Schema.String,
  features: Schema.Record(Schema.String, FeatureUsage),
  budget: Schema.Struct({
    daily: BudgetWindow,
    monthly: Schema.NullOr(BudgetWindow),
    per_request_token_ceiling: Schema.Number,
  }),
  last_updated: Schema.String,
});

export type UsageSummary = typeof UsageSummary.Type;

export const HistoryUsagePeriod = Schema.Struct({
  used: Schema.Number,
  limit: Schema.Number,
  percentage: Schema.Number,
});

const HistoryFeatureUsage = Schema.Struct({
  title: Schema.String,
  periods: Schema.Record(Schema.String, HistoryUsagePeriod),
});

export const UsageHistoryEntry = Schema.Struct({
  date: Schema.String,
  plan_type: Schema.String,
  features: Schema.Record(Schema.String, HistoryFeatureUsage),
});

export type UsageHistoryEntry = typeof UsageHistoryEntry.Type;

export const ActivityDay = Schema.Struct({
  date: Schema.String,
  count: Schema.Number,
  tokens: Schema.Number,
  input_tokens: Schema.Number,
  output_tokens: Schema.Number,
  cached_tokens: Schema.Number,
  reasoning_tokens: Schema.Number,
});

export type ActivityDay = typeof ActivityDay.Type;

export const UsageTier = Schema.Literals([
  "diamond",
  "gold",
  "silver",
  "bronze",
]);

export type UsageTier = typeof UsageTier.Type;

export const UsageActivity = Schema.Struct({
  days: Schema.Array(ActivityDay),
  total: Schema.Number,
  total_tokens: Schema.Number,
  streak: Schema.Number,
  percentile: Schema.NullOr(Schema.Number),
  tier: Schema.NullOr(UsageTier),
});

export type UsageActivity = typeof UsageActivity.Type;

export type Period = "day" | "month";

export type DayMetric = "actions" | "tokens";

export type DayRange = "week" | "month" | "year";

/** `formatCompactNumber`: 1000 → "1k", 1200000 → "1.2M". */
export const compact = (value: number): string => {
  if (value === 0) return "0";
  const absolute = Math.abs(value);
  const sign = value < 0 ? "-" : "";
  if (absolute < 1000) return sign + absolute.toString();
  if (absolute < 1000000) {
    const thousands = absolute / 1000;
    return (
      sign +
      (thousands % 1 === 0 ? thousands.toFixed(0) : thousands.toFixed(1)) +
      "k"
    );
  }
  if (absolute < 1000000000) {
    const millions = absolute / 1000000;
    return (
      sign +
      (millions % 1 === 0 ? millions.toFixed(0) : millions.toFixed(1)) +
      "M"
    );
  }
  const billions = absolute / 1000000000;
  return (
    sign +
    (billions % 1 === 0 ? billions.toFixed(0) : billions.toFixed(1)) +
    "B"
  );
};

/** `formatDateUTC(date, "short")`: "Jul 5", in UTC. */
export const shortUtc = (date: string): string =>
  new Date(date).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });

/** `formatDateUTC(date, "weekday")`: "Mon, Jul 5", in UTC. */
export const weekdayUtc = (date: string): string =>
  new Date(date).toLocaleDateString("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });

/** `formatDateUTC(date, "month")`: "Jul", in UTC. */
export const monthUtc = (date: string): string =>
  new Date(date).toLocaleDateString("en-US", {
    month: "short",
    timeZone: "UTC",
  });

/** `formatDate(iso, "short")`, in the reader's timezone. */
export const shortLocal = (iso: string): string =>
  new Date(iso).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
  });

/** `fmtTime`: local wall-clock time, e.g. "5:30 AM". */
export const timeLocal = (iso: string): string =>
  new Date(iso).toLocaleTimeString("en-US", {
    hour: "numeric",
    minute: "2-digit",
  });

/**
 * Only the warning states borrow status hues; the "fine" state is the caller's
 * base color, so a glance separates fine, watch-out and maxed.
 */
export const severityColor = (
  percentage: number,
  base: string = CHART_COLORS.accent,
): string => {
  if (percentage >= USAGE_DANGER_THRESHOLD) return CHART_COLORS.hit;
  if (percentage >= USAGE_WARN_THRESHOLD) return CHART_COLORS.near;
  return base;
};

/** Fraction (0-1) of the current window already elapsed. */
export const elapsedFraction = (resetIso: string, period: Period): number => {
  const end = new Date(resetIso);
  const start =
    period === "day"
      ? end.getTime() - 86_400_000
      : Date.UTC(end.getUTCFullYear(), end.getUTCMonth() - 1, 1);
  return Math.min(
    1,
    Math.max(0, (Date.now() - start) / (end.getTime() - start)),
  );
};

export type HeroGauge = {
  readonly used: number;
  readonly showPace: boolean;
  readonly willExceed: boolean;
  readonly cos: number;
  readonly sin: number;
};

/** The "where usage should be" tick, on the gauge's 100×100 overlay. */
export const heroGauge = (
  percent: number,
  resetIso: string | undefined,
  period: Period,
): HeroGauge => {
  const elapsed =
    resetIso === undefined ? 0 : elapsedFraction(resetIso, period);
  const pace = elapsed * 100;
  const projected = elapsed > 0.05 ? percent / elapsed : percent;
  const theta = ((230 - pace * 2.8) * Math.PI) / 180;
  return {
    used: Math.min(100, Math.round(percent)),
    showPace: resetIso !== undefined && pace > 2 && pace < 98,
    willExceed: resetIso !== undefined && percent < 100 && projected >= 100,
    cos: Math.cos(theta),
    sin: Math.sin(theta),
  };
};

export const heroResetText = (
  period: Period,
  resetIso: string | undefined,
): string => {
  if (resetIso === undefined) return "";
  return period === "day"
    ? `Resets at ${timeLocal(resetIso)}`
    : `Resets ${shortLocal(resetIso)}`;
};

export type MonthWindow = {
  readonly curMonth: number;
  readonly curYear: number;
  readonly daysInMonth: number;
  readonly name: string;
};

/** The month a reset timestamp closes (the reset is the first of next month). */
export const currentMonthWindow = (resetIso: string): MonthWindow => {
  const end = new Date(resetIso);
  const curMonth = (end.getUTCMonth() + 11) % 12;
  const curYear =
    curMonth === 11 ? end.getUTCFullYear() - 1 : end.getUTCFullYear();
  return {
    curMonth,
    curYear,
    daysInMonth: new Date(
      Date.UTC(end.getUTCFullYear(), end.getUTCMonth(), 0),
    ).getUTCDate(),
    name: monthUtc(new Date(Date.UTC(curYear, curMonth, 1)).toISOString()),
  };
};

const isInWindow = (date: Date, window: MonthWindow): boolean =>
  date.getUTCMonth() === window.curMonth &&
  date.getUTCFullYear() === window.curYear;

/** Latest cumulative month counter per calendar day; snapshots are hourly. */
const cumulativeByDay = (
  history: readonly UsageHistoryEntry[],
  window: MonthWindow,
  primary: string,
): Map<number, number> => {
  const byDay = new Map<number, number>();
  for (const entry of history) {
    const date = new Date(entry.date);
    if (!isInWindow(date, window)) continue;
    const used = entry.features[primary]?.periods.month?.used;
    if (used !== undefined) byDay.set(date.getUTCDate(), used);
  }
  return byDay;
};

export type AreaPoint = {
  readonly dom: number;
  readonly actual: number | null;
  readonly projected: number | null;
};

export type TrendSeries = {
  readonly rows: readonly AreaPoint[];
  readonly monthName: string;
  readonly runOutDom: number | null;
  readonly daysLeft: number;
  readonly showLimit: boolean;
  readonly limit: number;
  readonly yMax: number;
};

export const EMPTY_TREND: TrendSeries = {
  rows: [],
  monthName: "",
  runOutDom: null,
  daysLeft: 0,
  showLimit: false,
  limit: 0,
  yMax: 10,
};

/** Chart rows plus the run-out projection for the month the counter closes. */
export const buildTrendSeries = (
  byDay: Map<number, number>,
  daysInMonth: number,
  limit: number,
): Omit<TrendSeries, "monthName"> => {
  const rows: AreaPoint[] = [...byDay.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([dom, used]) => ({ dom, actual: used, projected: null }));
  const last = rows[rows.length - 1]!;
  const cumulative = last.actual ?? 0;
  const perDay = cumulative / Math.max(1, last.dom);
  const bridged = rows.slice(0, -1);
  bridged.push({ dom: last.dom, actual: last.actual, projected: cumulative });
  let runOutDom: number | null = null;
  for (let dom = last.dom + 1; dom <= daysInMonth; dom++) {
    const projected =
      Math.round((cumulative + perDay * (dom - last.dom)) * 10) / 10;
    bridged.push({ dom, actual: null, projected });
    if (runOutDom === null && limit > 0 && projected >= limit) runOutDom = dom;
  }
  const projectedEnd = cumulative + perDay * (daysInMonth - last.dom);
  const showLimit = limit > 0 && projectedEnd >= limit * 0.5;
  return {
    rows: bridged,
    runOutDom,
    daysLeft: runOutDom === null ? 0 : runOutDom - last.dom,
    showLimit,
    limit,
    yMax: showLimit
      ? Math.round(limit * 1.18)
      : Math.max(10, Math.round(Math.max(cumulative, projectedEnd) * 1.12)),
  };
};

/** `Trend`'s memo: the window from the live month counter, then the rows. */
export const trendSeries = (options: {
  readonly history: readonly UsageHistoryEntry[];
  readonly summary: UsageSummary;
  readonly primary: string;
}): TrendSeries => {
  const month = options.summary.features[options.primary]?.periods.month;
  const limit = month?.limit ?? 0;
  const resetIso = month?.reset_time;
  if (resetIso === undefined) return EMPTY_TREND;
  const window = currentMonthWindow(resetIso);
  const byDay = cumulativeByDay(options.history, window, options.primary);
  if (month.used !== undefined) {
    const historicalMax = Math.max(0, ...byDay.values());
    byDay.set(new Date().getUTCDate(), Math.max(month.used, historicalMax));
  }
  if (byDay.size < 1) return { ...EMPTY_TREND, monthName: window.name };
  return {
    ...buildTrendSeries(byDay, window.daysInMonth, limit),
    monthName: window.name,
    limit,
  };
};

/** `Stats`' engagement numbers for the month the history window closes. */
export const engagement = (options: {
  readonly summary: UsageSummary;
  readonly history: readonly UsageHistoryEntry[];
  readonly primary: string;
}): { dailyAvg: number; activeDays: number; elapsedDays: number } => {
  const elapsedDays = new Date().getUTCDate();
  const empty = { dailyAvg: 0, activeDays: 0, elapsedDays };
  const resetIso =
    options.summary.features[options.primary]?.periods.month?.reset_time;
  if (options.history.length === 0 || resetIso === undefined) return empty;
  const window = currentMonthWindow(resetIso);
  const byDay = new Map<number, number>();
  for (const entry of options.history) {
    const date = new Date(entry.date);
    if (!isInWindow(date, window)) continue;
    const day = entry.features[options.primary]?.periods.day;
    if (day?.used !== undefined) byDay.set(date.getUTCDate(), day.used);
  }
  if (byDay.size === 0) return empty;
  let total = 0;
  let activeDays = 0;
  for (const used of byDay.values()) {
    total += used;
    if (used > 0) activeDays += 1;
  }
  return {
    dailyAvg: Math.round(total / Math.max(1, elapsedDays)),
    activeDays,
    elapsedDays,
  };
};

export type DayRow = {
  readonly key: string;
  readonly label: string;
  readonly actions: number;
  readonly input: number;
  readonly output: number;
  readonly cached: number;
  readonly reasoning: number;
  readonly tokens: number;
};

/** The last `days` daily rollups, oldest first. */
export const dayRows = (
  activity: UsageActivity,
  days: number,
): readonly DayRow[] =>
  activity.days.slice(-days).map((day) => ({
    key: day.date,
    label: shortUtc(day.date),
    actions: day.count,
    input: day.input_tokens,
    output: day.output_tokens,
    cached: day.cached_tokens,
    reasoning: day.reasoning_tokens,
    tokens: day.tokens,
  }));

export const DAY_RANGES = [
  { key: "week", label: "Week", days: 7 },
  { key: "month", label: "Month", days: 30 },
  { key: "year", label: "Year", days: 365 },
] as const;

export type Cell = {
  readonly date: string;
  readonly count: number | null;
  readonly label: string;
};

/** The hover/aria line for one heatmap cell. */
const cellLabel = (
  date: string,
  day: ActivityDay | undefined,
  count: number | null,
): string => {
  if (count === null) return "";
  const tokens = day?.tokens ?? 0;
  return [
    `${count} ${count === 1 ? "action" : "actions"}`,
    tokens > 0 ? `${compact(tokens)} tokens` : null,
    weekdayUtc(date),
  ]
    .filter(Boolean)
    .join(" · ");
};

/** Five-step activity ramp, shared by the cells and the Less/More legend. */
export const INTENSITY_RAMP = [
  CHART_COLORS.empty,
  "rgba(0,187,255,0.3)",
  "rgba(0,187,255,0.52)",
  "rgba(0,187,255,0.78)",
  CHART_COLORS.accent,
] as const;

export const intensity = (count: number | null, max: number): string => {
  if (count === null) return "transparent";
  if (count === 0) return INTENSITY_RAMP[0];
  const ratio = count / max;
  if (ratio < 0.25) return INTENSITY_RAMP[1];
  if (ratio < 0.5) return INTENSITY_RAMP[2];
  if (ratio < 0.75) return INTENSITY_RAMP[3];
  return INTENSITY_RAMP[4];
};

/** Sunday-first weeks covering the activity window, with padding cells. */
export const heatmapColumns = (
  activity: UsageActivity,
): { readonly columns: readonly (readonly Cell[])[]; readonly max: number } => {
  const days = activity.days;
  if (days.length < 14) return { columns: [], max: 1 };
  const byDate = new Map(days.map((day) => [day.date, day]));
  const first = new Date(`${days[0]!.date}T00:00:00Z`);
  const last = new Date(`${days[days.length - 1]!.date}T00:00:00Z`);
  const cursor = new Date(first);
  cursor.setUTCDate(cursor.getUTCDate() - cursor.getUTCDay());
  const columns: Cell[][] = [];
  while (cursor <= last) {
    const column: Cell[] = [];
    for (let weekday = 0; weekday < 7; weekday++) {
      const key = cursor.toISOString().slice(0, 10);
      const inRange = cursor >= first && cursor <= last;
      const day = inRange ? byDate.get(key) : undefined;
      const count = inRange ? (day?.count ?? 0) : null;
      column.push({ date: key, count, label: cellLabel(key, day, count) });
      cursor.setUTCDate(cursor.getUTCDate() + 1);
    }
    columns.push(column);
  }
  return { columns, max: Math.max(1, ...days.map((day) => day.count)) };
};

export type ToolRow = {
  readonly key: string;
  readonly feature: FeatureUsage;
  readonly period: FeaturePeriod;
};

/** Tools, worst severity across both windows first, then title. */
export const toolRows = (
  summary: UsageSummary,
  primary: string,
  period: Period,
): readonly ToolRow[] => {
  const severity = (feature: FeatureUsage) =>
    Math.max(
      feature.periods.day?.percentage ?? 0,
      feature.periods.month?.percentage ?? 0,
    );
  const rows: ToolRow[] = [];
  for (const [key, feature] of Object.entries(summary.features)) {
    if (key === primary) continue;
    const usage = feature.periods[period];
    if (usage === undefined || usage.limit <= 0) continue;
    rows.push({ key, feature, period: usage });
  }
  return rows.sort(
    (a, b) =>
      severity(b.feature) - severity(a.feature) ||
      a.feature.title.localeCompare(b.feature.title),
  );
};

/** Personalized upsell line from real usage. */
export const upgradeReason = (summary: UsageSummary): string => {
  const budgetPct = summary.budget.daily.percentage;
  if (budgetPct >= USAGE_WARN_THRESHOLD) {
    return "You're near today's usage limit. Pro gives you much higher daily limits.";
  }
  const near = Object.values(summary.features).filter((feature) => {
    const period = feature.periods.day;
    return (
      period !== undefined &&
      period.limit > 0 &&
      period.used > 0 &&
      period.percentage >= USAGE_WARN_THRESHOLD
    );
  }).length;
  if (near > 0) {
    return `You're close to your limit on ${near} ${near === 1 ? "tool" : "tools"}. Pro gives you far more room.`;
  }
  return "Unlimited chat messages, much higher limits on every feature, and room for far larger tasks.";
};

export const TIERS = {
  diamond: { label: "Top 0.1%", src: "/badges/diamond.png", filter: "" },
  gold: { label: "Top 1%", src: "/badges/gold.png", filter: "" },
  silver: {
    label: "Top 10%",
    src: "/badges/gold.png",
    filter: "grayscale(1) brightness(1.12) contrast(0.97)",
  },
  bronze: {
    label: "Top 25%",
    src: "/badges/gold.png",
    filter:
      "sepia(1) saturate(2.2) hue-rotate(-26deg) brightness(0.8) contrast(1.05)",
  },
  locked: {
    label: "Top 25%",
    src: "/badges/gold.png",
    filter: "grayscale(1) brightness(0.5) blur(1.5px)",
  },
} as const;

/** A mass-market novel, rounded to the nearest ten thousand words. */
const WORDS_PER_NOVEL = 80_000;
const NOVELS_PER_SHELF = 30;
const WORDS_SPOKEN_PER_DAY = 16_000;
const WORDS_READ_PER_MINUTE = 238;
const WORDS_TYPED_PER_MINUTE = 40;
const WORDS_SPOKEN_PER_MINUTE = 150;
const WORDS_PER_PAGE = 250;
const PAGE_THICKNESS_MM = 0.1;
const WORDS_PER_EMAIL = 100;
const WORDS_PER_TOKEN = 0.75;

const WORKS = [
  {
    words: 587_287,
    one: "one full copy of War and Peace",
    many: (n: string) => `${n} copies of War and Peace`,
  },
  {
    words: 1_084_170,
    one: "all seven Harry Potter books, cover to cover",
    many: (n: string) => `all seven Harry Potter books, ${n} times over`,
  },
  {
    words: 481_103,
    one: "the whole Lord of the Rings trilogy",
    many: (n: string) => `${n} trips through the Lord of the Rings`,
  },
  {
    words: 884_647,
    one: "every play and sonnet Shakespeare wrote",
    many: (n: string) => `everything Shakespeare wrote, ${n} times`,
  },
  {
    words: 783_137,
    one: "the entire King James Bible",
    many: (n: string) => `${n} King James Bibles`,
  },
] as const;

/** One decimal, but never a trailing ".0". */
const num = (value: number): string => {
  const rounded = Math.round(value * 10) / 10;
  return rounded >= 100
    ? Math.round(rounded).toLocaleString("en-US")
    : String(rounded);
};

const plural = (value: number, one: string, many: string): string =>
  Math.round(value * 10) / 10 === 1 ? one : many;

const above = (value: number, floor: number, text: string): string | null =>
  value >= floor ? text : null;

const duration = (minutes: number, suffix: string): string | null => {
  const hours = minutes / 60;
  const days = hours / 24;
  const years = days / 365;
  if (years >= 1) return `${num(years)} years ${suffix}`;
  if (days >= 1) return `${num(days)} days ${suffix}`;
  return above(hours, 1, `${num(hours)} hours ${suffix}`);
};

type Comparison = (words: number) => string | null;

const COMPARISONS: readonly Comparison[] = [
  (words) => {
    const n = words / WORDS_PER_NOVEL;
    return above(n, 0.5, `${num(n)} ${plural(n, "novel", "novels")}`);
  },
  (words) => {
    const shelves = words / (WORDS_PER_NOVEL * NOVELS_PER_SHELF);
    return above(
      shelves,
      0.5,
      `${num(shelves)} packed ${plural(shelves, "bookshelf", "bookshelves")}`,
    );
  },
  (words) => {
    const pages = words / WORDS_PER_PAGE;
    const metres = (pages * PAGE_THICKNESS_MM) / 1000;
    if (metres >= 1) {
      return `a ${num(metres)}-metre stack of paper if you printed it`;
    }
    return above(pages, 100, `${num(pages)} printed pages`);
  },
  (words) => duration(words / WORDS_SPOKEN_PER_MINUTE, "of audiobook"),
  (words) =>
    duration(words / WORDS_READ_PER_MINUTE, "of reading without sleeping"),
  (words) =>
    duration(words / WORDS_TYPED_PER_MINUTE, "of typing without a break"),
  (words) => {
    const days = words / WORDS_SPOKEN_PER_DAY;
    const years = days / 365;
    if (years >= 1) {
      return `${num(years)} years of everything you'd say out loud`;
    }
    return above(days, 1, `${num(days)} days of everything you'd say out loud`);
  },
  (words) => {
    const emails = words / WORDS_PER_EMAIL;
    return above(emails, 50, `${num(emails)} emails' worth of writing`);
  },
  ...WORKS.map<Comparison>(({ words, one, many }) => (total) => {
    const n = total / words;
    if (n >= 2) return many(num(n));
    return above(n, 0.9, one);
  }),
];

/** Every comparison worth saying about a token total, in a stable order. */
export const tokenComparisons = (tokens: number): readonly string[] => {
  if (tokens <= 0) return [];
  const words = tokens * WORDS_PER_TOKEN;
  return COMPARISONS.map((say) => say(words)).filter(
    (line): line is string => line !== null,
  );
};
