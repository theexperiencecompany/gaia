import type { View } from "@effect/ui";
import { BUTTON_BASE } from "./SettingsControls";
import { CHART_COLORS, linear, sectorPath } from "./usageCharts";
import {
  CARD,
  CHART_CONTAINER_CLASS,
  HERO_TABS,
  InfoTip,
  icon,
  PillTabs,
} from "./usageControls";
import {
  compact,
  engagement,
  heroGauge,
  heroResetText,
  type Period,
  severityColor,
  type UsageHistoryEntry,
  type UsageSummary,
  upgradeReason,
} from "./usageData";
import { FIRE_PATHS, SPARKLES_PATHS } from "./usageIcons";
import type { Message, SettingsUsageH, SettingsUsageModel } from "./usageModel";
import { SettingsUsageMessage } from "./usageModel";

const Gauge = (
  h: SettingsUsageH,
  percent: number,
  resetIso: string | undefined,
  period: Period,
): View.Content<Message, never> => {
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

export const Hero = (
  h: SettingsUsageH,
  model: SettingsUsageModel,
  summary: UsageSummary,
): View.Content<Message, never> => {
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
): View.Content<Message, never> =>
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

export const Stats = (
  h: SettingsUsageH,
  summary: UsageSummary,
  history: readonly UsageHistoryEntry[],
  primary: string,
  streak: number,
): View.Content<Message, never> => {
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

export const Meter = (
  h: SettingsUsageH,
  percent: number,
  className: string,
): View.Content<Message, never> =>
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

export const UpgradeBanner = (
  h: SettingsUsageH,
  summary: UsageSummary,
): View.Content<Message, never> =>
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
