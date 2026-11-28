import type { View } from "@effect/ui";
import { Command, Component, Query, UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import { BUTTON_BASE, SettingsSkeleton } from "./SettingsControls";
import { SettingsShell } from "./SettingsLayout";
import {
  type AxisTick,
  areaPath,
  axisTicks,
  bands,
  CHART_COLORS,
  linear,
  monotonePath,
  niceTicks,
  pointPositions,
  rectanglePath,
  sectorPath,
  textHeight,
  textWidth,
} from "./usageCharts";
import {
  compact,
  DAY_RANGES,
  type DayMetric,
  type DayRange,
  dayRows,
  engagement,
  heatmapColumns,
  heroGauge,
  heroResetText,
  INTENSITY_RAMP,
  intensity,
  monthUtc,
  type Period,
  severityColor,
  TIERS,
  tokenComparisons,
  toolRows,
  trendSeries,
  type UsageActivity,
  UsageActivity as UsageActivitySchema,
  type UsageHistoryEntry,
  UsageHistoryEntry as UsageHistoryEntrySchema,
  type UsageSummary,
  UsageSummary as UsageSummarySchema,
  type UsageTier,
  upgradeReason,
} from "./usageData";
import {
  FIRE_PATHS,
  type IconPath,
  INFO_PATHS,
  SHARE_PATHS,
  SHUFFLE_PATHS,
  SPARKLES_PATHS,
} from "./usageIcons";

/**
 * `/settings/usage`, ported 1:1 from
 * `apps/web/src/features/settings/components/UsageSettings.tsx`,
 * `usage/UsageView.tsx`, `usage/DayByDay.tsx`, `usage/UsageHeatmap.tsx`,
 * `hooks/useUsage.ts` and `api/usageApi.ts`.
 *
 * Parity notes:
 *
 * - Every card, class and string comes from the React tree. The pill tabs are
 *   HeroUI's resolved `Tabs` DOM with the selected pill's background drawn on
 *   the tab button instead of HeroUI's measured cursor span, which is the same
 *   box without DOM measurement. The hero and Tools groups carry an
 *   `aria-label` React leaves off, the way `SettingsSelect` names its selects.
 * - Recharts is React-only, so the three chart surfaces are SVG built by
 *   `usageCharts.ts`. The viewBox, plot box, scales, monotone curves, bar
 *   rectangles, radial arc, axis labels and colors are the values Recharts
 *   2.15.4 renders for the same props; the gauge is 128×128, the trend 632×237
 *   and the day chart 440×112, the sizes the 672px settings column gives them.
 *   Which tick labels fit is measured from Inter's advance widths, the way
 *   Recharts measures the rendered text.
 * - Chart tooltips are hover overlays with React's tooltip markup, placed
 *   above the active point instead of Recharts' cursor-following wrapper; the
 *   heatmap's label rides on the cell's hover in CSS. Recharts' hover cursor
 *   line and bar band are not drawn.
 * - The token line keeps React's first comparison and the shuffle button; the
 *   six-second rotation is time-dependent, so it can never line up with a
 *   screenshot the way the resting state can.
 * - Not ported (React-only surface): the upgrade modal, the badge modal with
 *   its confetti and share card, the share-on-X button and the HeroUI
 *   tooltips (pace hint, feature descriptions).
 */

const CARD = "rounded-2xl bg-zinc-900/60";

const TAB_LIST =
  "relative flex h-fit gap-2 items-center flex-nowrap overflow-x-scroll scrollbar-hide rounded-full bg-zinc-800/80 p-0.5";
const TAB_BUTTON =
  "z-0 w-full py-1 flex group relative justify-center items-center cursor-pointer transition-opacity tap-highlight-transparent data-[disabled=true]:cursor-not-allowed data-[disabled=true]:opacity-30 data-[hover-unselected=true]:opacity-disabled outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-tiny rounded-full h-6";
const TAB_CONTENT =
  "relative z-10 whitespace-nowrap transition-colors text-xs font-medium";
const SELECTED_PILL = "bg-zinc-700 shadow-small";

const ICON_BUTTON_BASE =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-tiny gap-2 px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-transparent";

const CHIP_BASE =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 text-tiny rounded-full";

export const SettingsUsageModel = Schema.Struct({
  /** The hero's window; `null` follows the plan until the reader picks one. */
  heroWindow: Schema.NullOr(Schema.Literals(["day", "month"])),
  toolsPeriod: Schema.Literals(["day", "month"]),
  showAllTools: Schema.Boolean,
  dayMetric: Schema.Literals(["actions", "tokens"]),
  dayRange: Schema.Literals(["week", "month", "year"]),
  tokenLineIndex: Schema.Number,
  hoveredTrend: Schema.NullOr(Schema.Number),
  hoveredDay: Schema.NullOr(Schema.Number),
});

export type SettingsUsageModel = typeof SettingsUsageModel.Type;

export const SettingsUsageMessage = UiSchema.TaggedEnum({
  ChangedHeroWindow: { window: Schema.Literals(["day", "month"]) },
  ChangedToolsPeriod: { period: Schema.Literals(["day", "month"]) },
  PressedShowAll: {},
  PressedShowLess: {},
  ChangedDayMetric: { metric: Schema.Literals(["actions", "tokens"]) },
  ChangedDayRange: { range: Schema.Literals(["week", "month", "year"]) },
  PressedShuffle: {},
  HoveredTrend: { index: Schema.Number },
  UnhoveredTrend: {},
  HoveredDay: { index: Schema.Number },
  UnhoveredDay: {},
  RetriedUsage: {},
});

type SettingsUsageH = H<typeof SettingsUsageMessage.Type>;

export class GetUsageSummary extends Query.Service<GetUsageSummary>()(
  "Settings/GetUsageSummary",
  {
    success: UsageSummarySchema,
    error: ApiError,
    // React lets this go stale after a minute and refetches on focus.
    staleTime: "60 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api
          .request("/usage/summary", { method: "GET" }, UsageSummarySchema)
          .pipe(Effect.retry({ times: 2 }));
    }),
  );
}

export class GetUsageHistory extends Query.Service<GetUsageHistory>()(
  "Settings/GetUsageHistory",
  {
    success: Schema.Array(UsageHistoryEntrySchema),
    error: ApiError,
    staleTime: "5 minutes",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api
          .request(
            "/usage/history?days=30",
            { method: "GET" },
            Schema.Array(UsageHistoryEntrySchema),
          )
          .pipe(
            Effect.map((history) =>
              [...history].sort((a, b) => a.date.localeCompare(b.date)),
            ),
            Effect.retry({ times: 2 }),
          );
    }),
  );
}

export class GetUsageActivity extends Query.Service<GetUsageActivity>()(
  "Settings/GetUsageActivity",
  {
    success: UsageActivitySchema,
    error: ApiError,
    staleTime: "10 minutes",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api
          .request(
            "/usage/activity?days=365",
            { method: "GET" },
            UsageActivitySchema,
          )
          .pipe(Effect.retry({ times: 2 }));
    }),
  );
}

/** The error card's "Try again": React refetches the summary. */
export class RetryUsage extends Command.Service<RetryUsage>()(
  "Settings/RetryUsage",
  {
    invalidates: () => [GetUsageSummary],
  },
) {
  static readonly layer = this.toLayer(() => Effect.succeed(Component.noop));
}

const icon = (
  h: SettingsUsageH,
  paths: readonly IconPath[],
  className: string,
  size: number,
) =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size))
    .attr("height", String(size))
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .attr("aria-hidden", "true")
    .class(className)
    .children(
      paths.map((path) =>
        h.path
          .attr("d", path.d)
          .attr("fill", "currentColor")
          .attr("fill-rule", path.evenOdd === true ? "evenodd" : undefined),
      ),
    );

const InfoTip = (h: SettingsUsageH) =>
  h.span
    .class("cursor-default text-zinc-600 transition-colors hover:text-zinc-400")
    .children(icon(h, INFO_PATHS, "", 15));

/** HeroUI's `Tabs` pill group, with the selected tab carrying the cursor. */
const PillTabs = (
  h: SettingsUsageH,
  options: {
    readonly ariaLabel?: string;
    readonly className?: string;
    readonly tabClassName: string;
    readonly items: readonly { readonly key: string; readonly label: string }[];
    readonly selected: string;
    readonly onSelect: (key: string) => Message | undefined;
  },
) =>
  h.div
    .attr("data-slot", "base")
    .attr("aria-label", options.ariaLabel)
    .class(
      `inline-flex${options.className === undefined ? "" : ` ${options.className}`}`,
    )
    .children(
      h.div
        .attr("data-slot", "tabList")
        .attr("role", "tablist")
        .attr("aria-orientation", "horizontal")
        .attr("aria-label", options.ariaLabel)
        .class(TAB_LIST)
        .children(
          options.items.map((item) => {
            const selected = item.key === options.selected;
            return h.button
              .key(item.key)
              .attr("type", "button")
              .attr("role", "tab")
              .attr("data-key", item.key)
              .attr("data-selected", selected ? "true" : "false")
              .attr("aria-selected", selected ? "true" : "false")
              .attr("data-slot", "tab")
              .class(
                `${TAB_BUTTON} ${options.tabClassName}${
                  selected ? ` ${SELECTED_PILL}` : ""
                }`,
              )
              .on("click", () => options.onSelect(item.key))
              .children(
                h.div
                  .attr("data-slot", "tabContent")
                  .class(
                    `${TAB_CONTENT} ${
                      selected ? "text-zinc-100" : "text-zinc-500"
                    }`,
                  )
                  .children(item.label),
              );
          }),
        ),
    );

type Message = typeof SettingsUsageMessage.Type;

const HERO_TABS = [
  { key: "month", label: "Month" },
  { key: "day", label: "Today" },
] as const;

const TOOL_TABS = [
  { key: "day", label: "Today" },
  { key: "month", label: "Month" },
] as const;

const METRIC_TABS = [
  { key: "actions", label: "Actions" },
  { key: "tokens", label: "Tokens" },
] as const;

const RANGE_TABS = DAY_RANGES.map((range) => ({
  key: range.key,
  label: range.label,
}));

/** The chart wrapper `ChartContainer` renders around every Recharts child. */
const CHART_CONTAINER_CLASS =
  "flex aspect-square size-32 justify-center text-xs [&_.recharts-surface]:outline-hidden";

const Gauge = (
  h: SettingsUsageH,
  percent: number,
  resetIso: string | undefined,
  period: Period,
) => {
  const gauge = heroGauge(percent, resetIso, period);
  // RadialBarChart margins are 5px, so the gauge band is 118px across.
  const maxRadius = 59;
  const inner = 0.76 * maxRadius;
  const outer = maxRadius;
  const band = outer - inner;
  const gap = band * 0.1;
  const size = Math.trunc(band - 2 * gap);
  const barInner = inner - band / 2 + gap;
  const barOuter = barInner + size;
  const angle = linear([0, 100], [230, -50]);
  const track = sectorPath({
    cx: 64,
    cy: 64,
    innerRadius: barInner,
    outerRadius: barOuter,
    startAngle: 230,
    endAngle: -50,
    cornerRadius: 10,
  });
  const arc = sectorPath({
    cx: 64,
    cy: 64,
    innerRadius: barInner,
    outerRadius: barOuter,
    startAngle: 230,
    endAngle: angle(gauge.used),
    cornerRadius: 10,
  });

  return h.div.class("relative size-32 shrink-0").children(
    h.div
      .attr("data-slot", "chart")
      .class(CHART_CONTAINER_CLASS)
      .children(
        h.svg
          .attr("width", "128")
          .attr("height", "128")
          .attr("viewBox", "0 0 128 128")
          .attr("class", "recharts-surface")
          .style({ width: "100%", height: "100%" })
          .children(
            track === null
              ? undefined
              : h.path
                  .attr("d", track)
                  .attr("fill", CHART_COLORS.empty)
                  .attr("role", "img"),
            arc === null
              ? undefined
              : h.path
                  .attr("d", arc)
                  .attr("fill", severityColor(percent))
                  .attr("role", "img"),
          ),
      ),
    gauge.showPace
      ? h.svg
          .attr("viewBox", "0 0 100 100")
          .attr("class", "pointer-events-none absolute inset-0 h-full w-full")
          .attr("aria-hidden", "true")
          .children(
            h.line
              .attr("x1", String(50 + 37 * gauge.cos))
              .attr("y1", String(50 - 37 * gauge.sin))
              .attr("x2", String(50 + 46 * gauge.cos))
              .attr("y2", String(50 - 46 * gauge.sin))
              .attr(
                "stroke",
                gauge.willExceed ? CHART_COLORS.near : "rgba(255,255,255,0.9)",
              )
              .attr("stroke-width", "2.5")
              .attr("stroke-linecap", "round"),
          )
      : undefined,
    h.div
      .class("absolute inset-0 flex items-center justify-center")
      .children(
        h.span
          .class(
            "text-2xl font-semibold leading-none tracking-tight text-white tabular-nums",
          )
          .children(`${gauge.used}%`),
      ),
  );
};

const Hero = (
  h: SettingsUsageH,
  model: SettingsUsageModel,
  summary: UsageSummary,
) => {
  const isPro = summary.plan_type === "pro";
  const window = model.heroWindow ?? (isPro ? "month" : "day");
  const budget =
    window === "day" ? summary.budget.daily : summary.budget.monthly;
  const percent = budget?.percentage ?? 0;
  const resetIso = budget?.reset_time;

  return h.section
    .class(`${CARD} relative flex items-center gap-5 p-4`)
    .children(
      isPro
        ? PillTabs(h, {
            ariaLabel: "Allowance window",
            className: "absolute right-4 top-4",
            tabClassName: "px-3",
            items: HERO_TABS,
            selected: window,
            onSelect: (key) =>
              SettingsUsageMessage.ChangedHeroWindow({
                window: key === "day" ? "day" : "month",
              }),
          })
        : undefined,
      Gauge(h, percent, resetIso, window),
      h.div
        .class("min-w-0 flex-1")
        .children(
          h.div
            .class("flex items-center gap-1.5")
            .children(
              h.p
                .class("text-sm font-medium text-zinc-400")
                .children(window === "day" ? "Today" : "This month"),
              InfoTip(h),
            ),
          h.p
            .class("mt-1 text-xl font-semibold text-white")
            .children(
              window === "day"
                ? "of your daily allowance used"
                : "of your monthly allowance used",
            ),
          h.p
            .class("mt-2 text-[13px] text-zinc-500")
            .children(heroResetText(window, resetIso)),
        ),
    );
};

const StatCard = (
  h: SettingsUsageH,
  options: {
    readonly label: string;
    readonly value: string;
    readonly sub: string;
    readonly accent?: View.Input<typeof SettingsUsageMessage.Type, never>;
  },
) =>
  h.div
    .class(`${CARD} flex flex-col p-4`)
    .children(
      h.div
        .class("flex items-center justify-between")
        .children(
          h.p
            .class("text-xs font-medium text-zinc-500")
            .children(options.label),
          options.accent,
        ),
      h.p
        .class(
          "mt-2 text-2xl font-semibold tracking-tight text-white tabular-nums",
        )
        .children(options.value),
      h.p.class("mt-0.5 text-xs text-zinc-500").children(options.sub),
    );

const Stats = (
  h: SettingsUsageH,
  summary: UsageSummary,
  history: readonly UsageHistoryEntry[],
  primary: string,
  streak: number,
) => {
  const ceiling = summary.budget.per_request_token_ceiling;
  const { dailyAvg, activeDays, elapsedDays } = engagement({
    summary,
    history,
    primary,
  });
  return h.div.class("grid grid-cols-3 gap-3").children(
    StatCard(h, {
      label: "Daily average",
      value: dailyAvg.toLocaleString("en-US"),
      sub: "messages per day",
    }),
    StatCard(h, {
      label: "Active days",
      value: String(activeDays),
      sub: `of ${elapsedDays} days this month`,
      accent:
        streak > 0
          ? h.span
              .class(
                "flex cursor-default items-center gap-0.5 text-xs font-medium text-orange-400",
              )
              .children(icon(h, FIRE_PATHS, "", 13), String(streak))
          : undefined,
    }),
    StatCard(h, {
      label: "Max task",
      value: ceiling ? compact(ceiling) : "N/A",
      sub: "tokens / run",
    }),
  );
};

const Meter = (h: SettingsUsageH, percent: number, className: string) =>
  h.div
    .class(
      `relative w-full overflow-hidden rounded-full bg-zinc-800 ${className}`,
    )
    .children(
      h.div
        .class("h-full rounded-full transition-[width] duration-500 ease-out")
        .style({
          width: `${Math.min(100, Math.max(0, percent))}%`,
          backgroundColor: severityColor(percent),
        }),
    );

const TREND_WIDTH = 632;
const TREND_HEIGHT = 237;
const TREND_PLOT_TOP = 12;
const TREND_PLOT_BOTTOM = 207;

const HIT_AREA_CLASS = "fill-transparent";

/** The 30-day cumulative trend, as the AreaChart Recharts drew. */
const TrendChart = (
  h: SettingsUsageH,
  model: SettingsUsageModel,
  series: ReturnType<typeof trendSeries>,
) => {
  const values = series.rows.flatMap((row) =>
    [row.actual, row.projected].filter(
      (value): value is number => value !== null,
    ),
  );
  const domainMax = Math.max(series.yMax, ...values);
  const y = linear([0, domainMax], [TREND_PLOT_BOTTOM, TREND_PLOT_TOP]);
  const xs = pointPositions(series.rows.length, 0, TREND_WIDTH);
  const indexed = series.rows.map((row, index) => ({ row, index }));
  const actual = indexed
    .filter(({ row }) => row.actual !== null)
    .map(({ row, index }) => ({ x: xs[index]!, y: y(row.actual!) }));
  const projected = indexed
    .filter(({ row }) => row.projected !== null)
    .map(({ row, index }) => ({ x: xs[index]!, y: y(row.projected!) }));
  const labels = series.rows.map((row) => `${series.monthName} ${row.dom}`);
  const ticks = axisTicks({
    values: series.rows.map((row) => row.dom),
    coordinates: xs,
    sizeOf: (index) => textWidth(labels[index]!, 11),
    minTickGap: 40,
    box: [0, TREND_WIDTH],
    axis: "x",
  });
  const step = TREND_WIDTH / Math.max(1, series.rows.length - 1);
  const hovered =
    model.hoveredTrend === null ? undefined : series.rows[model.hoveredTrend];
  const hoveredPoint =
    hovered === undefined
      ? undefined
      : xs[model.hoveredTrend ?? 0] === undefined
        ? undefined
        : {
            x: xs[model.hoveredTrend ?? 0]!,
            y:
              hovered.actual !== null
                ? y(hovered.actual)
                : hovered.projected !== null
                  ? y(hovered.projected)
                  : undefined,
          };

  return h.div
    .class("relative flex aspect-[16/6] w-full justify-center text-xs")
    .children(
      h.svg
        .attr("width", "100%")
        .attr("height", "100%")
        .attr("viewBox", `0 0 ${TREND_WIDTH} ${TREND_HEIGHT}`)
        .attr("class", "recharts-surface")
        .on("mouseleave", SettingsUsageMessage.UnhoveredTrend())
        .children(
          h.defs.children(
            h.linearGradient
              .attr("id", "trajFill")
              .attr("x1", "0")
              .attr("y1", "0")
              .attr("x2", "0")
              .attr("y2", "1")
              .children(
                h.stop
                  .attr("offset", "0%")
                  .attr("stop-color", CHART_COLORS.healthy)
                  .attr("stop-opacity", "0.25"),
                h.stop
                  .attr("offset", "100%")
                  .attr("stop-color", CHART_COLORS.healthy)
                  .attr("stop-opacity", "0"),
              ),
          ),
          series.showLimit
            ? h.g.children(
                h.line
                  .attr("stroke", CHART_COLORS.reference)
                  .attr("stroke-dasharray", "4 4")
                  .attr("fill", "none")
                  .attr("stroke-width", "1")
                  .attr("x1", "0")
                  .attr("y1", String(y(series.limit)))
                  .attr("x2", String(TREND_WIDTH))
                  .attr("y2", String(y(series.limit))),
                h.svgText
                  .attr("font-size", "10")
                  .attr("x", String(TREND_WIDTH - 5))
                  .attr("y", String(y(series.limit) + 5))
                  .attr("class", "recharts-text recharts-label")
                  .attr("text-anchor", "end")
                  .attr("fill", CHART_COLORS.axisLabel)
                  .children(
                    h.tspan
                      .attr("x", String(TREND_WIDTH - 5))
                      .attr("dy", "0.71em")
                      .children(
                        `${series.limit.toLocaleString("en-US")} limit`,
                      ),
                  ),
              )
            : undefined,
          actual.length === 0
            ? undefined
            : h.path
                .attr("stroke-width", "2")
                .attr("fill", "url(#trajFill)")
                .attr("stroke", "none")
                .attr("d", areaPath(actual, TREND_PLOT_BOTTOM)),
          actual.length === 0
            ? undefined
            : h.path
                .attr("stroke", CHART_COLORS.healthy)
                .attr("stroke-width", "2")
                .attr("fill", "none")
                .attr("d", monotonePath(actual)),
          projected.length === 0
            ? undefined
            : h.path
                .attr("stroke", CHART_COLORS.near)
                .attr("stroke-width", "2")
                .attr("stroke-dasharray", "4 4")
                .attr("fill", "none")
                .attr("d", monotonePath(projected)),
          ticks
            .filter((tick) => tick.shown)
            .map((tick) =>
              h.svgText
                .key(String(tick.value))
                .attr("font-size", "11")
                .attr("x", String(tick.tickCoord))
                .attr("y", String(TREND_PLOT_BOTTOM + 18))
                .attr(
                  "class",
                  "recharts-text recharts-cartesian-axis-tick-value",
                )
                .attr("text-anchor", "middle")
                .attr("fill", CHART_COLORS.tick)
                .children(
                  h.tspan
                    .attr("x", String(tick.tickCoord))
                    .attr("dy", "0.71em")
                    .children(labels[tick.index] ?? ""),
                ),
            ),
          series.rows.map((row, index) =>
            h.rect
              .key(`hit-${row.dom}`)
              .attr("x", String(xs[index]! - step / 2))
              .attr("y", String(TREND_PLOT_TOP))
              .attr("width", String(step))
              .attr("height", String(TREND_PLOT_BOTTOM - TREND_PLOT_TOP))
              .attr("class", HIT_AREA_CLASS)
              .on("mouseenter", SettingsUsageMessage.HoveredTrend({ index })),
          ),
        ),
      hovered === undefined || hoveredPoint?.y === undefined
        ? undefined
        : h.div
            .class(
              "pointer-events-none absolute z-10 -translate-x-1/2 -translate-y-full",
            )
            .style({
              left: `${hoveredPoint.x}px`,
              top: `${hoveredPoint.y - 12}px`,
            })
            .children(
              h.div
                .class("rounded-lg bg-zinc-800 px-2.5 py-1.5 text-xs shadow-xl")
                .children(
                  h.p
                    .class("mb-1 text-zinc-400")
                    .children(`${series.monthName} ${hovered.dom}`),
                  h.div.class("flex items-center gap-1.5").children(
                    h.span.class("size-2 rounded-[2px]").style({
                      backgroundColor:
                        hovered.actual !== null
                          ? CHART_COLORS.healthy
                          : CHART_COLORS.near,
                    }),
                    h.span
                      .class("text-zinc-400")
                      .children(hovered.actual !== null ? "Sent" : "Projected"),
                    h.span
                      .class("pl-2 font-medium text-zinc-100 tabular-nums")
                      .children(
                        Number(
                          hovered.actual ?? hovered.projected ?? 0,
                        ).toLocaleString("en-US"),
                      ),
                  ),
                ),
            ),
    );
};

const Trend = (
  h: SettingsUsageH,
  model: SettingsUsageModel,
  series: ReturnType<typeof trendSeries>,
) => {
  const isEmpty = series.rows.every((row) => !row.actual && !row.projected);
  return h.section
    .class(`${CARD} p-5`)
    .children(
      h.div
        .class("mb-4 flex items-baseline justify-between")
        .children(
          h.div
            .class("flex items-center gap-1.5")
            .children(
              h.p
                .class("text-base font-semibold text-white")
                .children("Usage this month"),
              InfoTip(h),
            ),
          series.runOutDom === null
            ? undefined
            : h.p
                .class("text-[13px] font-medium text-amber-400")
                .children(
                  `On track to run out ${series.monthName} ${series.runOutDom} (${series.daysLeft} ${
                    series.daysLeft === 1 ? "day" : "days"
                  } left)`,
                ),
        ),
      series.rows.length === 0
        ? undefined
        : isEmpty
          ? h.div
              .class(
                "flex aspect-[16/6] w-full items-center justify-center text-sm text-zinc-600",
              )
              .children(
                `Nothing used yet this ${series.monthName}. Your trend will appear here.`,
              )
          : TrendChart(h, model, series),
    );
};

const DAY_WIDTH = 440;
const DAY_HEIGHT = 112;
const DAY_PLOT_TOP = 4;
const DAY_X0 = 34;
const DAY_PLOT_BOTTOM = 82;

const DayChart = (
  h: SettingsUsageH,
  model: SettingsUsageModel,
  rows: ReturnType<typeof dayRows>,
  metric: DayMetric,
  range: DayRange,
) => {
  const values = rows.map((row) => row[metric]);
  const ticks = niceTicks(0, Math.max(...values), 3);
  const domainMax = ticks[ticks.length - 1] ?? 0;
  const y = linear([0, domainMax], [DAY_PLOT_BOTTOM, DAY_PLOT_TOP]);
  const band = bands(rows.length, DAY_X0, DAY_WIDTH);
  const gap = band.step * 0.1;
  const raw = band.step - 2 * gap;
  const floored = raw > 1 ? Math.trunc(raw) : raw;
  // Fewer days, fatter bars: React caps a week's bars at 28px, a month's at 10.
  const size = Math.min(floored, range === "week" ? 28 : 10);
  const offset = gap + (floored - size) / 2;
  const isTokens = metric === "tokens";
  const color = isTokens ? CHART_COLORS.accent : CHART_COLORS.healthy;
  const seriesKey = isTokens ? "tokens" : "actions";
  const labels = rows.map((row) => row.label);
  const yLabels = ticks.map((tick) =>
    isTokens ? compact(tick) : String(tick),
  );
  const points = pointPositions(rows.length, DAY_X0, DAY_WIDTH);
  const isYear = range === "year";
  // A bar chart's category axis ticks on the band's centre; the year's area
  // chart uses a point scale, where the tick is the point itself.
  const centers = isYear
    ? points
    : band.starts.map((start) => start + band.step / 2);
  const hitWidth = isYear
    ? DAY_WIDTH / Math.max(1, rows.length - 1)
    : band.step;
  const xTicks = axisTicks({
    values: rows.map((_, index) => index),
    coordinates: centers,
    sizeOf: (index) => textWidth(labels[index]!, 11),
    minTickGap: 36,
    box: [0, DAY_WIDTH],
    axis: "x",
  });
  const yTicks = axisTicks({
    values: ticks as number[],
    coordinates: ticks.map((tick) => y(tick)),
    sizeOf: () => textHeight(10),
    minTickGap: 5,
    box: [0, DAY_HEIGHT],
    axis: "y",
  });
  const bars = rows.map((row, index) => {
    const x = band.starts[index]! + offset;
    const top = y(row[metric]);
    return {
      row,
      x,
      y: top,
      width: size,
      path: rectanglePath(x, top, size, DAY_PLOT_BOTTOM - top, 4),
    };
  });
  const hovered =
    model.hoveredDay === null ? undefined : bars[model.hoveredDay];

  return h.div
    .class("relative mt-3 flex aspect-auto h-28 w-full justify-center text-xs")
    .children(
      h.svg
        .attr("width", "100%")
        .attr("height", "100%")
        .attr("viewBox", `0 0 ${DAY_WIDTH} ${DAY_HEIGHT}`)
        .attr("class", "recharts-surface")
        .on("mouseleave", SettingsUsageMessage.UnhoveredDay())
        .children(
          isYear
            ? h.defs.children(
                h.linearGradient
                  .attr("id", `dayByDay-${seriesKey}`)
                  .attr("x1", "0")
                  .attr("y1", "0")
                  .attr("x2", "0")
                  .attr("y2", "1")
                  .children(
                    h.stop
                      .attr("offset", "0%")
                      .attr("stop-color", color)
                      .attr("stop-opacity", "0.3"),
                    h.stop
                      .attr("offset", "100%")
                      .attr("stop-color", color)
                      .attr("stop-opacity", "0"),
                  ),
              )
            : undefined,
          dayTicks(h, xTicks, labels),
          dayYTicks(h, yTicks, yLabels),
          isYear
            ? (() => {
                const line = rows.map((row, index) => ({
                  x: points[index]!,
                  y: y(row[metric]),
                }));
                return [
                  h.path
                    .key("area")
                    .attr("stroke-width", "2")
                    .attr("fill", `url(#dayByDay-${seriesKey})`)
                    .attr("stroke", "none")
                    .attr("d", areaPath(line, DAY_PLOT_BOTTOM)),
                  h.path
                    .key("line")
                    .attr("stroke", color)
                    .attr("stroke-width", "2")
                    .attr("fill", "none")
                    .attr("d", monotonePath(line)),
                ];
              })()
            : bars.map((bar) =>
                h.path
                  .key(`bar-${bar.row.key}`)
                  .attr("d", bar.path)
                  .attr("fill", color),
              ),
          rows.map((row, index) =>
            h.rect
              .key(`hit-${row.key}`)
              .attr("x", String(centers[index]! - hitWidth / 2))
              .attr("y", String(DAY_PLOT_TOP))
              .attr("width", String(hitWidth))
              .attr("height", String(DAY_PLOT_BOTTOM - DAY_PLOT_TOP))
              .attr("class", HIT_AREA_CLASS)
              .on("mouseenter", SettingsUsageMessage.HoveredDay({ index })),
          ),
        ),
      hovered === undefined
        ? undefined
        : h.div
            .class(
              "pointer-events-none absolute z-10 -translate-x-1/2 -translate-y-full",
            )
            .style({
              left: `${
                isYear
                  ? centers[model.hoveredDay ?? 0]!
                  : hovered.x + hovered.width / 2
              }px`,
              top: `${Math.min(hovered.y, DAY_PLOT_BOTTOM) - 8}px`,
            })
            .children(DayTooltip(h, hovered.row, metric)),
    );
};

const dayTicks = (
  h: SettingsUsageH,
  ticks: readonly AxisTick[],
  labels: readonly string[],
) =>
  ticks
    .filter((tick) => tick.shown)
    .map((tick) =>
      h.svgText
        .key(`x-${tick.value}`)
        .attr("font-size", "11")
        .attr("x", String(tick.tickCoord))
        .attr("y", String(DAY_PLOT_BOTTOM + 14))
        .attr("class", "recharts-text recharts-cartesian-axis-tick-value")
        .attr("text-anchor", "middle")
        .attr("fill", CHART_COLORS.tick)
        .children(
          h.tspan
            .attr("x", String(tick.tickCoord))
            .attr("dy", "0.71em")
            .children(labels[tick.index] ?? ""),
        ),
    );

const dayYTicks = (
  h: SettingsUsageH,
  ticks: readonly AxisTick[],
  labels: readonly string[],
) =>
  ticks
    .filter((tick) => tick.shown)
    .map((tick) =>
      h.svgText
        .key(`y-${tick.value}`)
        .attr("font-size", "10")
        .attr("x", "26")
        .attr("y", String(tick.tickCoord))
        .attr("class", "recharts-text recharts-cartesian-axis-tick-value")
        .attr("text-anchor", "end")
        .attr("fill", CHART_COLORS.tick)
        .children(
          h.tspan
            .attr("x", "26")
            .attr("dy", "0.355em")
            .children(labels[tick.index] ?? ""),
        ),
    );

const DayTooltip = (
  h: SettingsUsageH,
  row: ReturnType<typeof dayRows>[number],
  metric: DayMetric,
) => {
  if (metric === "actions") {
    return h.div
      .class("rounded-lg bg-zinc-800 px-2.5 py-1.5 text-xs shadow-xl")
      .children(
        h.p.class("mb-1 text-zinc-400").children(row.label),
        h.div
          .class("flex items-center gap-1.5")
          .children(
            h.span
              .class("size-2 rounded-[2px]")
              .style({ backgroundColor: CHART_COLORS.healthy }),
            h.span
              .class("font-medium text-zinc-100")
              .children(
                `${row.actions} ${row.actions === 1 ? "action" : "actions"}`,
              ),
          ),
      );
  }
  if (row.tokens === 0) {
    return h.div
      .class("rounded-lg bg-zinc-800 px-2.5 py-1.5 text-xs shadow-xl")
      .children(
        h.p.class("text-zinc-400").children(row.label),
        h.p.class("mt-0.5 text-zinc-500").children("Nothing used"),
      );
  }
  const detail = [
    { name: "of input, cached", value: row.cached },
    { name: "of output, reasoning", value: row.reasoning },
  ].filter((entry) => entry.value > 0);
  return h.div
    .class("min-w-44 rounded-lg bg-zinc-800 px-2.5 py-2 text-xs shadow-xl")
    .children(
      h.div
        .class("flex items-baseline justify-between gap-4")
        .children(
          h.p.class("text-zinc-400").children(row.label),
          h.p
            .class("font-semibold tabular-nums text-zinc-100")
            .children(compact(row.tokens)),
        ),
      h.div.class("mt-1.5 flex flex-col gap-1").children(
        [
          { name: "Input", value: row.input, color: CHART_COLORS.accent },
          { name: "Output", value: row.output, color: CHART_COLORS.healthy },
        ].map((part) =>
          h.div
            .key(part.name)
            .class("flex items-center gap-1.5")
            .children(
              h.span
                .class("size-2 shrink-0 rounded-[2px]")
                .style({ backgroundColor: part.color }),
              h.span.class("flex-1 text-zinc-400").children(part.name),
              h.span
                .class("tabular-nums text-zinc-200")
                .children(part.value.toLocaleString("en-US")),
            ),
        ),
      ),
      detail.length === 0
        ? undefined
        : h.div
            .class(
              "mt-1.5 flex flex-col gap-1 border-t border-zinc-700/70 pt-1.5",
            )
            .children(
              detail.map((entry) =>
                h.div
                  .key(entry.name)
                  .class("flex items-center gap-1.5")
                  .children(
                    h.span.class("flex-1 text-zinc-500").children(entry.name),
                    h.span
                      .class("tabular-nums text-zinc-400")
                      .children(entry.value.toLocaleString("en-US")),
                  ),
              ),
            ),
    );
};

const TokenScaleLine = (
  h: SettingsUsageH,
  model: SettingsUsageModel,
  tokens: number,
) => {
  const lines = tokenComparisons(tokens);
  if (lines.length === 0) return undefined;
  const index = model.tokenLineIndex % lines.length;
  return h.div.class("mt-2 flex items-center gap-1").children(
    h.p
      .class("min-w-0 flex-1 truncate text-[13px] text-zinc-500")
      .children(
        "That's about ",
        h.span.class("font-medium text-zinc-300").children(lines[index] ?? ""),
        ".",
      ),
    lines.length > 1
      ? h.button
          .attr("type", "button")
          .attr("aria-label", "Show another comparison")
          .class(
            `${ICON_BUTTON_BASE} rounded-full size-6 min-w-6 shrink-0 text-zinc-500 data-[hover=true]:text-zinc-200`,
          )
          .on("click", SettingsUsageMessage.PressedShuffle())
          .children(icon(h, SHUFFLE_PATHS, "", 13))
      : undefined,
  );
};

const DayByDay = (
  h: SettingsUsageH,
  model: SettingsUsageModel,
  activity: UsageActivity,
) => {
  const range = DAY_RANGES.find((entry) => entry.key === model.dayRange)!;
  const rows = dayRows(activity, range.days);
  const totalActions = rows.reduce((sum, row) => sum + row.actions, 0);
  const totalTokens = rows.reduce((sum, row) => sum + row.tokens, 0);
  const isTokens = model.dayMetric === "tokens";
  const total = isTokens ? totalTokens : totalActions;
  const isEmpty = total === 0;
  const rangeLabel = range.label.toLowerCase();

  return h.section.class(`${CARD} flex min-w-0 flex-1 flex-col p-5`).children(
    h.div.class("flex items-center justify-between gap-3").children(
      h.div
        .class("flex items-center gap-1.5")
        .children(
          h.p
            .class("text-base font-semibold text-white")
            .children("Day by day"),
          InfoTip(h),
        ),
      PillTabs(h, {
        ariaLabel: "Metric",
        className: "shrink-0",
        tabClassName: "px-2.5",
        items: METRIC_TABS,
        selected: model.dayMetric,
        onSelect: (key) =>
          SettingsUsageMessage.ChangedDayMetric({
            metric: key === "tokens" ? "tokens" : "actions",
          }),
      }),
    ),
    h.div.class("mt-1.5 flex items-center justify-between gap-3").children(
      h.p
        .class("min-w-0 truncate text-[13px] text-zinc-500")
        .children(
          h.span
            .class("font-medium tabular-nums text-zinc-300")
            .children(compact(total)),
          ` ${isTokens ? "tokens" : "actions"} in the last ${rangeLabel}`,
        ),
      PillTabs(h, {
        ariaLabel: "Range",
        className: "shrink-0",
        tabClassName: "px-2.5",
        items: RANGE_TABS,
        selected: model.dayRange,
        onSelect: (key) =>
          SettingsUsageMessage.ChangedDayRange({
            range: key === "week" ? "week" : key === "year" ? "year" : "month",
          }),
      }),
    ),
    isEmpty
      ? h.div
          .class(
            "flex h-28 w-full items-center justify-center text-sm text-zinc-600",
          )
          .children(`Nothing in the last ${rangeLabel}.`)
      : DayChart(h, model, rows, model.dayMetric, model.dayRange),
    isTokens && totalTokens > 0
      ? TokenScaleLine(h, model, totalTokens)
      : undefined,
  );
};

const Medal = (
  h: SettingsUsageH,
  tier: keyof typeof TIERS,
  className: string,
) => {
  const art = TIERS[tier];
  return h.img
    .attr("src", art.src)
    .attr("alt", "")
    .attr("aria-hidden", "true")
    .attr("draggable", "false")
    .attr("width", "96")
    .attr("height", "96")
    .attr("class", `object-contain ${className}`)
    .attr("style", art.filter === "" ? undefined : `filter:${art.filter}`);
};

const ActivityBadge = (h: SettingsUsageH, tier: UsageTier | null) => {
  if (tier === null) {
    return h.div
      .class(
        "flex w-44 shrink-0 flex-col items-center justify-start gap-1 rounded-2xl bg-zinc-900/60 p-4 text-center",
      )
      .children(
        Medal(h, "locked", "size-28 opacity-80"),
        h.p
          .class("mt-1 text-sm font-semibold text-zinc-400")
          .children("Top 25%"),
        h.p
          .class("text-[11px] leading-tight text-zinc-600")
          .children("Keep using GAIA to earn your first badge"),
      );
  }
  const art = TIERS[tier];
  return h.button
    .attr("type", "button")
    .class(
      "z-0 group relative box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 min-w-20 text-small [&>svg]:max-w-[theme(spacing.8)] motion-reduce:transition-none text-default-foreground data-[hover=true]:opacity-hover flex h-auto w-44 shrink-0 flex-col items-center justify-start gap-1 rounded-2xl bg-zinc-900/60 p-4 text-center transition-colors data-[hover=true]:bg-zinc-800/70",
    )
    .children(
      Medal(h, tier, "size-28"),
      h.p.class("mt-1 text-lg font-semibold text-white").children(art.label),
      h.p
        .class("text-[11px] leading-tight text-zinc-500")
        .children("of GAIA users by activity"),
    );
};

const Heatmap = (h: SettingsUsageH, activity: UsageActivity) => {
  const { columns, max } = heatmapColumns(activity);
  if (columns.length === 0) return undefined;
  return h.section.class("rounded-2xl bg-zinc-900/60 p-5").children(
    h.div.class("mb-4 flex items-center justify-between gap-3").children(
      h.div
        .class("flex items-center gap-2")
        .children(
          h.p
            .class("text-base font-semibold text-white")
            .children("GAIA's activity"),
          h.p
            .class("text-[13px] text-zinc-500")
            .children(
              h.span
                .class("font-medium tabular-nums text-zinc-300")
                .children(compact(activity.total)),
              " actions",
            ),
          activity.streak > 0
            ? h.div
                .class(`${CHIP_BASE} text-default-700 bg-orange-500/15`)
                .children(
                  h.span
                    .class(
                      "flex-1 flex items-center gap-1 px-2 text-xs font-medium text-orange-400",
                    )
                    .children(
                      icon(h, FIRE_PATHS, "", 13),
                      `${activity.streak}-day streak`,
                    ),
                )
            : undefined,
        ),
      h.button
        .attr("type", "button")
        .attr("aria-label", "Share on X")
        .class(
          `${ICON_BUTTON_BASE} rounded-small min-w-8 w-8 h-8 shrink-0 text-zinc-400 data-[hover=true]:text-zinc-100`,
        )
        .children(icon(h, SHARE_PATHS, "", 16)),
    ),
    h.div.class("flex gap-[3px]").children(
      columns.map((column, index) => {
        const month = new Date(`${column[0]!.date}T00:00:00Z`).getUTCMonth();
        const previous =
          index > 0
            ? new Date(
                `${columns[index - 1]![0]!.date}T00:00:00Z`,
              ).getUTCMonth()
            : -1;
        return h.div
          .key(column[0]!.date)
          .class("flex-1 text-[9px] leading-none text-zinc-500")
          .children(
            h.span
              .class("whitespace-nowrap")
              .children(month === previous ? "" : monthUtc(column[0]!.date)),
          );
      }),
    ),
    h.div.class("relative mt-1 flex gap-[3px]").children(
      columns.map((column) =>
        h.div
          .key(column[0]!.date)
          .class("flex flex-1 flex-col gap-[3px]")
          .children(
            column.map((cell) =>
              cell.count === null
                ? h.div.key(cell.date).class("aspect-square rounded-[2px]")
                : h.div
                    .key(cell.date)
                    .attr("role", "img")
                    .attr("aria-label", cell.label)
                    .class("group relative aspect-square rounded-[2px]")
                    .style({
                      backgroundColor: intensity(cell.count, max),
                    })
                    .children(
                      h.div
                        .class(
                          "pointer-events-none absolute bottom-full left-1/2 z-10 mb-1 hidden -translate-x-1/2 whitespace-nowrap rounded-md bg-zinc-800 px-2 py-1 text-xs font-medium text-zinc-100 shadow-xl group-hover:block",
                        )
                        .children(cell.label),
                    ),
            ),
          ),
      ),
    ),
    h.div
      .class(
        "mt-3 flex items-center justify-end gap-1.5 text-[11px] text-zinc-500",
      )
      .children(
        h.span.children("Less"),
        INTENSITY_RAMP.map((color) =>
          h.div
            .key(color)
            .class("size-2.5 rounded-[2px]")
            .style({ backgroundColor: color }),
        ),
        h.span.children("More"),
      ),
  );
};

const FeatureRow = (
  h: SettingsUsageH,
  row: ReturnType<typeof toolRows>[number],
  proLimit: number | undefined,
) => {
  const showPro = proLimit !== undefined && proLimit > row.period.limit;
  return h.div
    .key(row.key)
    .class("flex items-center gap-4 py-3")
    .children(
      h.span
        .class(
          "w-36 shrink-0 cursor-default truncate text-sm font-medium text-zinc-200",
        )
        .children(row.feature.title),
      Meter(h, row.period.percentage, "h-1.5 flex-1"),
      h.span
        .class(
          "min-w-16 shrink-0 text-right text-xs tabular-nums text-zinc-500",
        )
        .children(
          h.span
            .class(row.period.used > row.period.limit ? "text-[#ff453a]" : "")
            .children(row.period.used.toLocaleString("en-US")),
          `/${row.period.limit.toLocaleString("en-US")}`,
          showPro
            ? h.span
                .class("text-zinc-600")
                .children(` · ${compact(proLimit)} on Pro`)
            : undefined,
        ),
    );
};

const BlurStack = (h: SettingsUsageH) =>
  h.div.class("pointer-events-none absolute inset-x-0 bottom-0 h-24").children(
    h.div
      .style({
        position: "absolute",
        inset: "0",
        overflow: "hidden",
      })
      .children(
        [
          [0.5, 0, 12.5, 25, 37.5, 1],
          [1, 12.5, 25, 37.5, 50, 2],
          [2, 25, 37.5, 50, 62.5, 3],
          [4, 37.5, 50, 62.5, 75, 4],
          [8, 50, 62.5, 75, 87.5, 5],
          [16, 62.5, 75, 87.5, 100, 6],
          [32, 75, 87.5, 100, 100, 7],
          [64, 87.5, 100, 100, 100, 8],
        ].map(([blur, start, solidStart, solidEnd, end, zIndex]) => {
          const maskImage = `linear-gradient(rgba(0,0,0,0) ${start}%, rgb(0,0,0) ${solidStart}%, rgb(0,0,0) ${solidEnd}%, rgba(0,0,0,0) ${end}%)`;
          return h.div.key(String(zIndex)).style({
            opacity: "1",
            position: "absolute",
            inset: "0",
            zIndex: String(zIndex),
            maskImage,
            borderRadius: "0",
            pointerEvents: "none",
            backdropFilter: `blur(${blur}px)`,
          });
        }),
      ),
  );

const Tools = (
  h: SettingsUsageH,
  model: SettingsUsageModel,
  summary: UsageSummary,
  primary: string,
) => {
  const rows = toolRows(summary, primary, model.toolsPeriod);
  const COLLAPSED = 8;
  const canCollapse = rows.length > COLLAPSED;
  const visible =
    model.showAllTools || !canCollapse ? rows : rows.slice(0, COLLAPSED);
  return h.section.class(`${CARD} relative overflow-hidden p-5`).children(
    h.div.class("mb-1 flex items-center justify-between").children(
      h.h3.class("text-base font-semibold text-white").children("Tools"),
      PillTabs(h, {
        ariaLabel: "Tools period",
        className: "shrink-0",
        tabClassName: "px-3",
        items: TOOL_TABS,
        selected: model.toolsPeriod,
        onSelect: (key) =>
          SettingsUsageMessage.ChangedToolsPeriod({
            period: key === "month" ? "month" : "day",
          }),
      }),
    ),
    rows.length === 0
      ? h.p.class("py-6 text-sm text-zinc-600").children("No tool usage yet.")
      : h.div
          .class("flex flex-col divide-y divide-zinc-800/70")
          .children(
            visible.map((row) =>
              FeatureRow(
                h,
                row,
                summary.plan_type !== "pro"
                  ? row.feature.upgrade?.[model.toolsPeriod]
                  : undefined,
              ),
            ),
          ),
    canCollapse && model.showAllTools
      ? h.div
          .class("mt-3 flex justify-center")
          .children(
            h.button
              .attr("type", "button")
              .class(
                `${CHIP_BASE} bg-default text-default-foreground cursor-pointer`,
              )
              .on("click", SettingsUsageMessage.PressedShowLess())
              .children(
                h.span
                  .class("flex-1 text-inherit font-normal px-1")
                  .children("Show less"),
              ),
          )
      : undefined,
    canCollapse && !model.showAllTools
      ? [
          BlurStack(h),
          h.div
            .class("absolute inset-x-0 bottom-3 z-20 flex justify-center")
            .children(
              h.button
                .attr("type", "button")
                .class(
                  `${CHIP_BASE} bg-default/40 text-default-700 cursor-pointer`,
                )
                .on("click", SettingsUsageMessage.PressedShowAll())
                .children(
                  h.span
                    .class("flex-1 text-inherit font-normal px-1")
                    .children("Show more"),
                ),
            ),
        ]
      : undefined,
  );
};

const UpgradeBanner = (h: SettingsUsageH, summary: UsageSummary) =>
  h.div
    .class(`${CARD} flex items-center gap-3.5 px-4 py-3.5`)
    .children(
      h.div
        .class(
          "flex size-9 shrink-0 items-center justify-center rounded-xl bg-primary/10",
        )
        .children(icon(h, SPARKLES_PATHS, "text-primary", 18)),
      h.div
        .class("min-w-0 flex-1")
        .children(
          h.p
            .class("text-sm font-semibold text-white")
            .children("Subscribe to GAIA Pro"),
          h.p
            .class("truncate text-[13px] text-zinc-500")
            .children(upgradeReason(summary)),
        ),
      h.button
        .attr("type", "button")
        .class(
          `${BUTTON_BASE} px-3 min-w-16 h-8 text-tiny gap-2 rounded-small bg-primary text-primary-foreground shrink-0 font-medium`,
        )
        .children("Upgrade"),
    );

const Section = (
  h: SettingsUsageH,
  model: SettingsUsageModel,
  summary: UsageSummary,
  history: readonly UsageHistoryEntry[],
  activity: UsageActivity | undefined,
) => {
  const isPro = summary.plan_type === "pro";
  const primary = summary.primary_feature;
  const series = trendSeries({ history, summary, primary });
  return h.div
    .class("mx-auto flex w-full max-w-2xl flex-col gap-4 pb-4")
    .children(
      isPro ? undefined : UpgradeBanner(h, summary),
      Hero(h, model, summary),
      Stats(h, summary, history, primary, activity?.streak ?? 0),
      series.rows.length === 0 ? undefined : Trend(h, model, series),
      activity === undefined
        ? undefined
        : h.div
            .class("flex items-stretch gap-4")
            .children(
              DayByDay(h, model, activity),
              ActivityBadge(h, activity.tier),
            ),
      activity === undefined ? undefined : Heatmap(h, activity),
      Tools(h, model, summary, primary),
    );
};

const UsageSkeleton = (h: SettingsUsageH) =>
  h.div
    .class("mx-auto flex w-full max-w-2xl flex-col gap-4 pb-4")
    .children(
      SettingsSkeleton(h, "h-[62px] w-full rounded-2xl"),
      h.div
        .class("flex items-center gap-5 rounded-2xl bg-zinc-900/60 p-4")
        .children(
          SettingsSkeleton(h, "size-32 shrink-0 rounded-full"),
          h.div
            .class("flex-1")
            .children(
              SettingsSkeleton(h, "h-3.5 w-28 rounded-full"),
              SettingsSkeleton(h, "mt-2 h-5 w-56 rounded-full"),
              SettingsSkeleton(h, "mt-3 h-3 w-32 rounded-full"),
            ),
        ),
      h.div
        .class("grid grid-cols-3 gap-3")
        .children(
          [0, 1, 2].map((index) =>
            h.div
              .key(String(index))
              .class("rounded-2xl bg-zinc-900/60 p-4")
              .children(
                SettingsSkeleton(h, "h-3 w-20 rounded-full"),
                SettingsSkeleton(h, "mt-3 h-7 w-16 rounded-lg"),
                SettingsSkeleton(h, "mt-2 h-3 w-24 rounded-full"),
              ),
          ),
        ),
      h.div
        .class("rounded-2xl bg-zinc-900/60 p-5")
        .children(
          SettingsSkeleton(h, "h-4 w-44 rounded-full"),
          SettingsSkeleton(h, "mt-4 aspect-[16/6] w-full rounded-xl"),
        ),
      h.div
        .class("flex items-stretch gap-4")
        .children(
          h.div
            .class("min-w-0 flex-1 rounded-2xl bg-zinc-900/60 p-5")
            .children(
              SettingsSkeleton(h, "h-4 w-28 rounded-full"),
              SettingsSkeleton(h, "mt-4 h-28 w-full rounded-xl"),
            ),
          h.div
            .class(
              "flex w-44 shrink-0 flex-col items-center rounded-2xl bg-zinc-900/60 p-4",
            )
            .children(
              SettingsSkeleton(h, "size-28 rounded-full"),
              SettingsSkeleton(h, "mt-3 h-4 w-20 rounded-full"),
            ),
        ),
      h.div
        .class("rounded-2xl bg-zinc-900/60 p-5")
        .children(
          SettingsSkeleton(h, "h-4 w-64 rounded-full"),
          SettingsSkeleton(h, "mt-4 h-32 w-full rounded-xl"),
        ),
      h.div
        .class("rounded-2xl bg-zinc-900/60 p-5")
        .children(
          h.div
            .class("flex items-center justify-between")
            .children(
              SettingsSkeleton(h, "h-4 w-16 rounded-full"),
              SettingsSkeleton(h, "h-6 w-28 rounded-full"),
            ),
          h.div
            .class("mt-4 flex flex-col gap-4")
            .children(
              [0, 1, 2, 3, 4].map((index) =>
                h.div
                  .key(String(index))
                  .class("flex items-center gap-4")
                  .children(
                    SettingsSkeleton(h, "h-3.5 w-32 shrink-0 rounded-full"),
                    SettingsSkeleton(h, "h-1.5 flex-1 rounded-full"),
                    SettingsSkeleton(h, "h-3 w-12 shrink-0 rounded-full"),
                  ),
              ),
            ),
        ),
    );

const UsageError = (h: SettingsUsageH) =>
  h.div
    .class(
      "mx-auto flex w-full max-w-2xl flex-col items-center gap-3 rounded-2xl bg-zinc-900/60 p-10 text-center",
    )
    .children(
      h.p
        .class("text-sm font-medium text-zinc-200")
        .children("Couldn't load your usage"),
      h.p
        .class("max-w-sm text-xs text-zinc-500")
        .children(
          "Your usage is still being tracked. This page just couldn't reach it. Try again in a moment.",
        ),
      h.button
        .attr("type", "button")
        .class(
          `${BUTTON_BASE} px-3 min-w-16 h-8 text-tiny gap-2 rounded-full bg-primary/20 text-primary-600 mt-1 font-medium`,
        )
        .on("click", SettingsUsageMessage.RetriedUsage())
        .children("Try again"),
    );

const historyOf = (
  result: AsyncResult.AsyncResult<readonly UsageHistoryEntry[], ApiError>,
) =>
  AsyncResult.match(result, {
    onInitial: () => [] as readonly UsageHistoryEntry[],
    onFailure: () => [] as readonly UsageHistoryEntry[],
    onSuccess: ({ value }) => value,
  });

const activityOf = (result: AsyncResult.AsyncResult<UsageActivity, ApiError>) =>
  AsyncResult.match(result, {
    onInitial: () => undefined,
    onFailure: () => undefined,
    onSuccess: ({ value }) => value,
  });

const SettingsUsageDef = Html.component({
  name: "SettingsUsagePage",
  model: SettingsUsageModel,
  message: SettingsUsageMessage,
  queries: {
    summary: { query: GetUsageSummary, args: () => ({}) },
    history: { query: GetUsageHistory, args: () => ({}) },
    activity: { query: GetUsageActivity, args: () => ({}) },
  },
});

export const SettingsUsagePageNoDeps = SettingsUsageDef.make({
  init: () => ({
    heroWindow: null,
    toolsPeriod: "day",
    showAllTools: false,
    dayMetric: "actions",
    dayRange: "month",
    tokenLineIndex: 0,
    hoveredTrend: null,
    hoveredDay: null,
  }),

  update: {
    ChangedHeroWindow: ($, { window }) => $.evolve({ heroWindow: window }),
    ChangedToolsPeriod: ($, { period }) => $.evolve({ toolsPeriod: period }),
    PressedShowAll: ($) => $.evolve({ showAllTools: true }),
    PressedShowLess: ($) => $.evolve({ showAllTools: false }),
    // The token line's six-second rotation is time-dependent, so the port
    // keeps React's first comparison until the reader shuffles.
    ChangedDayMetric: ($, { metric }) =>
      $.evolve({
        dayMetric: metric,
        tokenLineIndex: metric === "tokens" ? 0 : $.model.tokenLineIndex,
      }),
    ChangedDayRange: ($, { range }) =>
      $.evolve({ dayRange: range, hoveredDay: null }),
    PressedShuffle: ($) =>
      $.evolve({ tokenLineIndex: $.model.tokenLineIndex + 1 }),
    HoveredTrend: ($, { index }) => $.evolve({ hoveredTrend: index }),
    UnhoveredTrend: ($) => $.evolve({ hoveredTrend: null }),
    HoveredDay: ($, { index }) => $.evolve({ hoveredDay: index }),
    UnhoveredDay: ($) => $.evolve({ hoveredDay: null }),
    RetriedUsage: ($) => $.run(RetryUsage.make()),
  },

  view: (h, model) =>
    SettingsShell(
      h,
      AsyncResult.match(h.queries.summary, {
        onInitial: () => UsageSkeleton(h),
        onFailure: () => UsageError(h),
        onSuccess: ({ value }) =>
          Section(
            h,
            model,
            value,
            historyOf(h.queries.history),
            activityOf(h.queries.activity),
          ),
      }),
    ),
});

export const SettingsUsagePage = SettingsUsagePageNoDeps.pipe(
  Component.provide([
    GetUsageSummary.layer,
    GetUsageHistory.layer,
    GetUsageActivity.layer,
    RetryUsage.layer,
  ]),
);
