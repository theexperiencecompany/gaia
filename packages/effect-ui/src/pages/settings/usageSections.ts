import type { View } from "@effect/ui";
import { BUTTON_BASE, SettingsSkeleton } from "./SettingsControls";
import { ActivityBadge, Heatmap } from "./usageActivity";
import {
  trendSeries,
  type UsageActivity,
  type UsageHistoryEntry,
  type UsageSummary,
} from "./usageData";
import { DayByDay } from "./usageDayByDay";
import { Hero, Stats, UpgradeBanner } from "./usageHero";
import type { Message, SettingsUsageH, SettingsUsageModel } from "./usageModel";
import { SettingsUsageMessage } from "./usageModel";
import { Tools } from "./usageToolsCard";
import { Trend } from "./usageTrendChart";

export const Section = (
  h: SettingsUsageH,
  model: SettingsUsageModel,
  summary: UsageSummary,
  history: readonly UsageHistoryEntry[],
  activity: UsageActivity | undefined,
): View.Content<Message, never> => {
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

export const UsageSkeleton = (
  h: SettingsUsageH,
): View.Content<Message, never> =>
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

export const UsageError = (h: SettingsUsageH): View.Content<Message, never> =>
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
