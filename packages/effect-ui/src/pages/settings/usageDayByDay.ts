import type { View } from "@effect/ui";
import {
  CARD,
  ICON_BUTTON_BASE,
  InfoTip,
  icon,
  METRIC_TABS,
  PillTabs,
  RANGE_TABS,
} from "./usageControls";
import {
  compact,
  DAY_RANGES,
  dayRows,
  tokenComparisons,
  type UsageActivity,
} from "./usageData";
import { DayChart } from "./usageDayChart";
import { SHUFFLE_PATHS } from "./usageIcons";
import type { Message, SettingsUsageH, SettingsUsageModel } from "./usageModel";
import { SettingsUsageMessage } from "./usageModel";

const TokenScaleLine = (
  h: SettingsUsageH,
  model: SettingsUsageModel,
  tokens: number,
): View.Content<Message, never> | undefined => {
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

export const DayByDay = (
  h: SettingsUsageH,
  model: SettingsUsageModel,
  activity: UsageActivity,
): View.Content<Message, never> => {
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
