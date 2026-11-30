import type { View } from "@effect/ui";
import { CHIP_BASE, ICON_BUTTON_BASE, icon } from "./usageControls";
import {
  compact,
  heatmapColumns,
  INTENSITY_RAMP,
  intensity,
  monthUtc,
  TIERS,
  type UsageActivity,
  type UsageTier,
} from "./usageData";
import { FIRE_PATHS, SHARE_PATHS } from "./usageIcons";
import type { Message, SettingsUsageH } from "./usageModel";

const Medal = (
  h: SettingsUsageH,
  tier: keyof typeof TIERS,
  className: string,
): View.Content<Message, never> => {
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

export const ActivityBadge = (
  h: SettingsUsageH,
  tier: UsageTier | null,
): View.Content<Message, never> => {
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

export const Heatmap = (
  h: SettingsUsageH,
  activity: UsageActivity,
): View.Content<Message, never> | undefined => {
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
