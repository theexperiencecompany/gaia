import type { View } from "@effect/ui";
import {
  areaPath,
  axisTicks,
  CHART_COLORS,
  linear,
  monotonePath,
  pointPositions,
  textWidth,
} from "./usageCharts";
import { CARD, InfoTip } from "./usageControls";
import type { trendSeries } from "./usageData";
import type { Message, SettingsUsageH, SettingsUsageModel } from "./usageModel";
import { SettingsUsageMessage } from "./usageModel";

const TREND_WIDTH = 632;
const TREND_HEIGHT = 237;
const TREND_PLOT_TOP = 12;
const TREND_PLOT_BOTTOM = 207;

export const HIT_AREA_CLASS = "fill-transparent";

/** The 30-day cumulative trend, as the AreaChart Recharts drew. */
const TrendChart = (
  h: SettingsUsageH,
  model: SettingsUsageModel,
  series: ReturnType<typeof trendSeries>,
): View.Content<Message, never> => {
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

export const Trend = (
  h: SettingsUsageH,
  model: SettingsUsageModel,
  series: ReturnType<typeof trendSeries>,
): View.Content<Message, never> => {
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
