import { Component } from "@effect/ui";
import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  RetryUsage,
  SettingsUsageMessage,
  SettingsUsagePageNoDeps,
} from "../src/pages/settings/SettingsUsagePage";
import {
  areaPath,
  linear,
  monotonePath,
  niceTicks,
  pointPositions,
} from "../src/pages/settings/usageCharts";
import {
  currentMonthWindow,
  trendSeries,
} from "../src/pages/settings/usageData";
import { ApiError } from "../src/services/Api";

const DAY = 86_400_000;
const now = new Date();
const todayUtc = Date.UTC(
  now.getUTCFullYear(),
  now.getUTCMonth(),
  now.getUTCDate(),
);
const monthReset = new Date(
  Date.UTC(now.getUTCFullYear(), now.getUTCMonth() + 1, 1),
).toISOString();
const dayReset = new Date(todayUtc + DAY).toISOString();
const monthName = currentMonthWindow(monthReset).name;

/** Thirty daily rollups ending today, one action per day index. */
const activityDays = Array.from({ length: 30 }, (_, index) => ({
  date: new Date(todayUtc - (29 - index) * DAY).toISOString().slice(0, 10),
  count: index,
  tokens: index * 1000,
  input_tokens: index * 600,
  output_tokens: index * 400,
  cached_tokens: index * 100,
  reasoning_tokens: index * 50,
}));

const activity = {
  days: activityDays,
  total: 435,
  total_tokens: 435_000,
  streak: 7,
  percentile: 88,
  tier: "gold" as const,
};

const period = (used: number, limit: number, reset: string) => ({
  used,
  limit,
  percentage: limit === 0 ? 0 : (used / limit) * 100,
  remaining: Math.max(0, limit - used),
  reset_time: reset,
});

const feature = (
  title: string,
  description: string,
  day: ReturnType<typeof period>,
  month: ReturnType<typeof period>,
  upgrade = { day: 500, month: 5000 },
) => ({ title, description, upgrade, periods: { day, month } });

const summary = {
  user_id: "user-1",
  plan_type: "free",
  primary_feature: "chat",
  budget: {
    daily: { percentage: 42, reset_time: dayReset },
    monthly: null,
    per_request_token_ceiling: 200_000,
  },
  features: {
    chat: feature(
      "Chat",
      "Chat with GAIA",
      period(42, 100, dayReset),
      period(321, 1000, monthReset),
    ),
    web_search: feature(
      "Web Search",
      "Search the web",
      period(8, 10, dayReset),
      period(60, 100, monthReset),
      { day: 20, month: 200 },
    ),
    image_generation: feature(
      "Images",
      "Generate images",
      period(0, 0, dayReset),
      period(0, 0, monthReset),
    ),
  },
  last_updated: new Date().toISOString(),
};

const history = activityDays.map((day, index) => ({
  date: day.date,
  plan_type: "free",
  features: {
    chat: {
      title: "Chat",
      periods: {
        day: { used: 2, limit: 100, percentage: 2 },
        month: { used: index * 3, limit: 1000, percentage: index * 0.3 },
      },
    },
  },
}));

const initialModel = {
  heroWindow: null,
  toolsPeriod: "day" as const,
  showAllTools: false,
  dayMetric: "actions" as const,
  dayRange: "month" as const,
  tokenLineIndex: 0,
  hoveredTrend: null,
  hoveredDay: null,
};

const loaded = { summary, history, activity };

/** The gauge's resting arc for the fixture's 42%: Recharts' own geometry. */
const GAUGE_42 =
  "M 35.50126647052048,97.96346806814228 A5.5,5.5,0,0,1,27.260896086179997,98.17410159184197 A50.176,50.176,0,0,1,39.31384837109128,20.31676644575716 A5.5,5.5,0,0,1,47.10480328505257,23.00918024772828 L47.10480328505257,23.00918024772828 A5.5,5.5,0,0,1,44.72575182927838,29.893368189552426 A39.176,39.176,0,0,0,35.31514798055221,90.68217083789065 A5.5,5.5,0,0,1,35.50126647052048,97.96346806814228Z";

/** The month chart's last bar (29 actions of a 30-point axis). */
/** The week chart's last bar: 28px wide, as React caps a week's bars. */
const WEEK_BAR =
  "M396.8,10.6 A4,4,0,0,1,400.8,6.6 L420.8,6.6 A4,4,0,0,1,424.8,10.6 L424.8,78 A4,4,0,0,1,420.8,82 L400.8,82 A4,4,0,0,1,396.8,78 Z";

const LAST_BAR =
  "M427.82,10.6 A4,4,0,0,1,431.82,6.6 L433.82,6.6 A4,4,0,0,1,437.82,10.6 L437.82,78 A4,4,0,0,1,433.82,82 L431.82,82 A4,4,0,0,1,427.82,78 Z";

/** One tab inside the pill group its label names. */
const tabIn = (group: string, name: string) =>
  Locator.inside(
    HtmlLocator.role("tablist", { name: group }),
    HtmlLocator.role("tab", { name }),
  );

const trendAreaPath = () => {
  const series = trendSeries({ history, summary, primary: "chat" });
  const values = series.rows.flatMap((row) =>
    [row.actual, row.projected].filter(
      (value): value is number => value !== null,
    ),
  );
  const y = linear([0, Math.max(series.yMax, ...values)], [207, 12]);
  const xs = pointPositions(series.rows.length, 0, 632);
  const points = series.rows
    .map((row, index) => ({ row, index }))
    .filter(({ row }) => row.actual !== null)
    .map(({ row, index }) => ({ x: xs[index]!, y: y(row.actual!) }));
  return areaPath(points, 207);
};

it.effect("the loaded usage renders React's cards and numbers", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsUsagePageNoDeps, {});
    scene.given(initialModel, loaded);

    // Free plan: the upgrade banner leads.
    scene.expect(Locator.text("Subscribe to GAIA Pro")).toExist();
    // One tool is already at 80% of its daily limit.
    scene
      .expect(
        Locator.text(
          "You're close to your limit on 1 tool. Pro gives you far more room.",
        ),
      )
      .toExist();
    scene.expect(HtmlLocator.role("button", { name: "Upgrade" })).toExist();

    // Hero: the daily window, its gauge reading, and the pace copy.
    scene.expect(Locator.text("Today", { exact: true })).toExist();
    scene.expect(Locator.text("of your daily allowance used")).toExist();
    scene.expect(Locator.text("42%")).toExist();
    scene.expect(Locator.text("Resets at ", { exact: false })).toExist();

    // Stats row.
    for (const label of [
      "Daily average",
      "Active days",
      "Max task",
      "messages per day",
      "tokens / run",
      "200k",
    ]) {
      scene.expect(Locator.text(label, { exact: true })).toExist();
    }
    scene
      .expect(
        Locator.text(`of ${new Date().getUTCDate()} days this month`, {
          exact: false,
        }),
      )
      .toExist();
    scene.expect(Locator.text("7", { exact: true })).toExist();

    // Trend, day-by-day, activity and tools cards.
    scene.expect(Locator.text("Usage this month")).toExist();
    scene.expect(Locator.text("Day by day")).toExist();
    scene.expect(Locator.text("GAIA's activity")).toExist();
    scene.expect(Locator.text("7-day streak")).toExist();
    scene.expect(Locator.text("Top 1%")).toExist();
    scene.expect(Locator.text("of GAIA users by activity")).toExist();
    scene.expect(Locator.text("Tools")).toExist();
    scene.expect(Locator.text("8/10", { exact: false })).toExist();
    scene.expect(Locator.text("· 20 on Pro", { exact: false })).toExist();
  }),
);

it.effect("the charts draw the Recharts geometry for the plotted values", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsUsagePageNoDeps, {});
    scene.given(initialModel, loaded);

    // The gauge's arc is Recharts' rounded sector for the same percent.
    scene.expect(Locator.attr("d", GAUGE_42)).toExist();
    // The month chart's last bar sits where the band scale puts it.
    scene.expect(Locator.attr("d", LAST_BAR)).toExist();
    // The trend's fill covers the actual series, baseline included.
    scene.expect(Locator.attr("d", trendAreaPath())).toExist();
    // The run-out projection is the dashed amber curve.
    scene.expect(Locator.attr("stroke-dasharray", "4 4")).toExist();
    // The axis' top label is nudged inside the chart box, as Recharts does.
    scene.expect(Locator.attr("y", "7.5")).toExist();
  }),
);

it.effect("an empty history paints the trend's empty state", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsUsagePageNoDeps, {});
    scene.given(initialModel, {
      ...loaded,
      history: [],
      summary: {
        ...summary,
        features: {
          ...summary.features,
          chat: feature(
            "Chat",
            "Chat with GAIA",
            period(0, 100, dayReset),
            period(0, 1000, monthReset),
          ),
        },
      },
    });

    // A zero live counter gives the single point the empty copy replaces.
    scene
      .expect(
        Locator.text(
          `Nothing used yet this ${monthName}. Your trend will appear here.`,
        ),
      )
      .toExist();
    scene
      .expect(Locator.text("On track to run out", { exact: false }))
      .toBeAbsent();
  }),
);

it.effect("an inactive account paints the day and tools empty states", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsUsagePageNoDeps, {});
    scene.given(initialModel, {
      summary: {
        ...summary,
        budget: {
          ...summary.budget,
          daily: { percentage: 0, reset_time: dayReset },
        },
        features: {
          chat: feature(
            "Chat",
            "Chat with GAIA",
            period(0, 100, dayReset),
            period(0, 1000, monthReset),
          ),
        },
      },
      history: [],
      activity: {
        days: activityDays.map((day) => ({ ...day, count: 0, tokens: 0 })),
        total: 0,
        total_tokens: 0,
        streak: 0,
        percentile: null,
        tier: null,
      },
    });

    scene.expect(Locator.text("Nothing in the last month.")).toExist();
    scene.expect(Locator.text("No tool usage yet.")).toExist();
    scene.expect(Locator.text("0%")).toExist();
    // No badge is earned, so the locked card paints.
    scene
      .expect(Locator.text("Keep using GAIA to earn your first badge"))
      .toExist();
  }),
);

it.effect("a short activity window hides the heatmap", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsUsagePageNoDeps, {});
    scene.given(initialModel, {
      ...loaded,
      activity: { ...activity, days: activityDays.slice(0, 10) },
    });

    scene.expect(Locator.text("GAIA's activity")).toBeAbsent();
    scene.expect(Locator.text("Day by day")).toExist();
  }),
);

it.effect(
  "a failed summary paints the error card and the retry refetches",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(SettingsUsagePageNoDeps, {});
      scene
        .given(initialModel, {})
        .keepPending("history")
        .keepPending("activity")
        .loadFailed("summary", new ApiError({ status: 500, message: "boom" }));

      scene.expect(Locator.text("Couldn't load your usage")).toExist();
      scene.expect(Locator.text("Usage this month")).toBeAbsent();

      scene.click(HtmlLocator.role("button", { name: "Try again" }));
      scene.expectExact(RetryUsage);
      // The retry refetches the summary, and its answer paints the page.
      scene.resolve(RetryUsage, Component.noop);
      scene.loaded("summary", summary);
      scene.expect(Locator.text("Usage this month")).toExist();
    }),
);

it.effect("the summary's first answer is a skeleton, not an error", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsUsagePageNoDeps, {});
    scene
      .given(initialModel, {})
      .keepPending("summary")
      .keepPending("history")
      .keepPending("activity");

    scene.expect(Locator.attr("data-loaded", "false")).toHaveCount(39);
    scene.expect(Locator.text("Couldn't load your usage")).toBeAbsent();
    scene.expect(Locator.text("Usage this month")).toBeAbsent();
  }),
);

it.effect("a failed history leaves the trend on the live counter", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsUsagePageNoDeps, {});
    scene
      .given(initialModel, { summary, activity })
      .loadFailed("history", new ApiError({ status: 500, message: "boom" }));

    scene.expect(Locator.text("Usage this month")).toExist();
    scene.expect(Locator.text("Day by day")).toExist();
  }),
);

it.effect("the Tools switch lists the other window's counters", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsUsagePageNoDeps, {});
    scene.given(initialModel, loaded);

    scene.expect(Locator.text("8/10", { exact: false })).toExist();
    scene.expect(Locator.text("60/100", { exact: false })).toBeAbsent();

    scene.click(tabIn("Tools period", "Month"));

    scene.expect(Locator.text("60/100", { exact: false })).toExist();
    scene.expect(Locator.text("8/10", { exact: false })).toBeAbsent();
    scene
      .expect(tabIn("Tools period", "Month"))
      .toHaveAttribute("aria-selected", "true");
  }),
);

it.effect("more than eight tools collapse behind Show more", () =>
  Effect.gen(function* () {
    const tools = Object.fromEntries(
      Array.from({ length: 10 }, (_, index) => [
        `tool_${index}`,
        feature(
          `Tool ${index}`,
          `Description ${index}`,
          period(index, 100, dayReset),
          period(index, 1000, monthReset),
        ),
      ]),
    );
    const scene = yield* HtmlScene.make(SettingsUsagePageNoDeps, {});
    scene.given(initialModel, {
      ...loaded,
      summary: {
        ...summary,
        features: { chat: summary.features.chat, ...tools },
      },
    });

    // Worst-severity first: Tool 9 through Tool 2 are the eight visible rows.
    scene.expect(Locator.text("Tool 1", { exact: true })).toBeAbsent();
    scene.expect(Locator.text("Show more")).toExist();

    scene.click(HtmlLocator.role("button", { name: "Show more" }));
    scene.expect(Locator.text("Tool 1", { exact: true })).toExist();
    scene.expect(Locator.text("Show less")).toExist();

    scene.click(HtmlLocator.role("button", { name: "Show less" }));
    scene.expect(Locator.text("Tool 1", { exact: true })).toBeAbsent();
  }),
);

it.effect(
  "a pro plan leads with the monthly window and can switch to today",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(SettingsUsagePageNoDeps, {});
      scene.given(initialModel, {
        ...loaded,
        summary: {
          ...summary,
          plan_type: "pro",
          budget: {
            ...summary.budget,
            monthly: { percentage: 12, reset_time: monthReset },
          },
        },
      });

      scene.expect(Locator.text("Subscribe to GAIA Pro")).toBeAbsent();
      scene.expect(Locator.text("of your monthly allowance used")).toExist();
      scene.expect(Locator.text("12%")).toExist();

      scene.click(tabIn("Allowance window", "Today"));
      scene.expect(Locator.text("of your daily allowance used")).toExist();
      scene.expect(Locator.text("42%")).toExist();
    }),
);

it.effect("the day chart switches metric and range", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsUsagePageNoDeps, {});
    scene.given(initialModel, loaded);

    scene.expect(Locator.text("435 actions in the last month")).toExist();
    scene.click(HtmlLocator.role("tab", { name: "Week" }));
    scene.expect(Locator.text("in the last week", { exact: false })).toExist();
    // A week's bars are capped at 28px, so the last one is this rectangle.
    scene.expect(Locator.attr("d", WEEK_BAR)).toExist();

    scene.click(HtmlLocator.role("tab", { name: "Tokens" }));
    scene
      .expect(Locator.text("tokens in the last week", { exact: false }))
      .toExist();
    // The token line names a comparison and offers another.
    scene.expect(Locator.text("That's about", { exact: false })).toExist();
    scene
      .expect(HtmlLocator.role("button", { name: "Show another comparison" }))
      .toExist();
  }),
);

it.effect("the token line shuffles to another comparison", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(SettingsUsagePageNoDeps, {});
    story
      .loaded("summary", summary)
      .loaded("history", history)
      .loaded("activity", activity);

    story.send(SettingsUsageMessage.ChangedDayMetric({ metric: "tokens" }));
    assert.strictEqual(story.model.dayMetric, "tokens");
    assert.strictEqual(story.model.tokenLineIndex, 0);

    story.send(SettingsUsageMessage.PressedShuffle());
    assert.strictEqual(story.model.tokenLineIndex, 1);

    // Switching back and returning starts the comparisons over.
    story.send(SettingsUsageMessage.ChangedDayMetric({ metric: "actions" }));
    story.send(SettingsUsageMessage.ChangedDayMetric({ metric: "tokens" }));
    assert.strictEqual(story.model.tokenLineIndex, 0);
  }),
);

it.effect("the year range draws the filled line over the year's points", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsUsagePageNoDeps, {});
    scene.given({ ...initialModel, dayRange: "year" }, loaded);

    // 365 days, but the fixture has 30, so the chart plots all thirty on the
    // point scale the AreaChart uses.
    const ticks = niceTicks(0, 29, 3);
    const y = linear([0, ticks[ticks.length - 1]!], [82, 4]);
    const xs = pointPositions(30, 34, 440);
    const points = activityDays.map((day, index) => ({
      x: xs[index]!,
      y: y(day.count),
    }));
    scene.expect(Locator.attr("d", areaPath(points, 82))).toExist();
    scene.expect(Locator.attr("d", monotonePath(points))).toExist();
    scene.expect(Locator.text("in the last year", { exact: false })).toExist();
  }),
);

it.effect("hovering a day shows React's tooltip for that bar", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SettingsUsagePageNoDeps, {});
    scene.given({ ...initialModel, hoveredDay: 29 }, loaded);

    scene.expect(Locator.text("29 actions")).toExist();
  }),
);

it.effect("hovering the trend shows the sent value for that day", () =>
  Effect.gen(function* () {
    const { rows, monthName: seriesMonth } = trendSeries({
      history,
      summary,
      primary: "chat",
    });
    const first = rows.findIndex((row) => row.actual !== null);
    const scene = yield* HtmlScene.make(SettingsUsagePageNoDeps, {});
    scene.given({ ...initialModel, hoveredTrend: first }, loaded);

    scene.expect(Locator.text("Sent")).toExist();
    scene
      .expect(
        Locator.text(`${seriesMonth} ${rows[first]!.dom}`, { exact: true }),
      )
      .toExist();
  }),
);
