import type { View } from "@effect/ui";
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
  textHeight,
  textWidth,
} from "./usageCharts";
import {
  compact,
  type DayMetric,
  type DayRange,
  type dayRows,
} from "./usageData";
import type { Message, SettingsUsageH, SettingsUsageModel } from "./usageModel";
import { SettingsUsageMessage } from "./usageModel";
import { HIT_AREA_CLASS } from "./usageTrendChart";

const DAY_WIDTH = 440;
const DAY_HEIGHT = 112;
const DAY_PLOT_TOP = 4;
const DAY_X0 = 34;
const DAY_PLOT_BOTTOM = 82;

export const DayChart = (
  h: SettingsUsageH,
  model: SettingsUsageModel,
  rows: ReturnType<typeof dayRows>,
  metric: DayMetric,
  range: DayRange,
): View.Content<Message, never> => {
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
): View.Content<Message, never> => {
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
