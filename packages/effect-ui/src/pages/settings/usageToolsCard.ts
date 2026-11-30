import type { View } from "@effect/ui";
import { CARD, CHIP_BASE, PillTabs, TOOL_TABS } from "./usageControls";
import { compact, toolRows, type UsageSummary } from "./usageData";
import { Meter } from "./usageHero";
import type { Message, SettingsUsageH, SettingsUsageModel } from "./usageModel";
import { SettingsUsageMessage } from "./usageModel";

const FeatureRow = (
  h: SettingsUsageH,
  row: ReturnType<typeof toolRows>[number],
  proLimit: number | undefined,
): View.Content<Message, never> => {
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

const BlurStack = (h: SettingsUsageH): View.Content<Message, never> =>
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

export const Tools = (
  h: SettingsUsageH,
  model: SettingsUsageModel,
  summary: UsageSummary,
  primary: string,
): View.Content<Message, never> => {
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
