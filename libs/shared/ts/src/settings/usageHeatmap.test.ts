import { describe, expect, it } from "vitest";
import type { ActivityDay, UsageActivity } from "../types";
import {
  activityShareText,
  heatmapLevel,
  heatmapWeeks,
  monthAbove,
} from "./usageHeatmap";

const DAY_MS = 86_400_000;

/** A run of days from a Wednesday, each as busy as its place in the run. */
const activity = (length: number): UsageActivity => {
  const days = Array.from(
    { length },
    (_, index): ActivityDay => ({
      date: new Date(Date.UTC(2026, 11, 2) + index * DAY_MS)
        .toISOString()
        .slice(0, 10),
      count: index,
      tokens: index === 1 ? 1200 : 0,
      input_tokens: 0,
      output_tokens: 0,
      cached_tokens: 0,
      reasoning_tokens: 0,
    }),
  );
  return {
    days,
    percentile: null,
    streak: 0,
    tier: null,
    total: 0,
    total_tokens: 0,
  };
};

describe("the year as weeks", () => {
  it("starts each week on Sunday, and pads the first and last", () => {
    const { weeks, max } = heatmapWeeks(activity(32));
    expect(weeks.map((week) => week.length)).toEqual([7, 7, 7, 7, 7]);
    expect(weeks[0].map(({ count }) => count)).toEqual([
      null,
      null,
      null,
      0,
      1,
      2,
      3,
    ]);
    expect(max).toBe(31);
  });

  it("says what a day held, and nothing for a padding day", () => {
    const [first] = heatmapWeeks(activity(32)).weeks;
    expect(first[0].label).toBe("");
    expect(first[3].label).toBe("0 actions · Wed, Dec 2");
    expect(first[4].label).toBe("1 action · 1.2k tokens · Thu, Dec 3");
  });

  it("names a month only over the week it starts in", () => {
    const { weeks } = heatmapWeeks(activity(40));
    expect(weeks.map((_, index) => monthAbove(weeks, index))).toEqual([
      "",
      "Dec",
      "",
      "",
      "",
      "Jan",
      "",
    ]);
  });

  it.each([
    [3, ""],
    [4, "Dec"],
  ])(
    "with %i weeks of the first month, writes %j above it",
    (weeksIn, name) => {
      const { weeks } = heatmapWeeks(activity(60));
      // From the first Sunday in December; January starts four weeks on.
      expect(monthAbove(weeks.slice(5 - weeksIn), 0)).toBe(name);
    },
  );

  it("is no picture under two weeks", () => {
    expect(heatmapWeeks(activity(13)).weeks).toEqual([]);
  });

  it.each([
    [0, 0],
    [1, 1],
    [24, 1],
    [25, 2],
    [50, 3],
    [75, 4],
    [100, 4],
  ])("draws %i of 100 at level %i", (count, level) => {
    expect(heatmapLevel(count, 100)).toBe(level);
  });
});

describe("what someone posts about it", () => {
  it.each([
    [
      { tier: "gold", streak: 12 },
      "I'm in the Top 1% of GAIA users by activity, a 12-day streak. Meet your proactive AI assistant.",
    ],
    [
      { tier: null, streak: 0 },
      "I'm building my streak on GAIA. Meet your proactive AI assistant.",
    ],
  ] as const)("claims only what is true: %o", (standing, text) => {
    expect(activityShareText(standing)).toBe(text);
  });
});
