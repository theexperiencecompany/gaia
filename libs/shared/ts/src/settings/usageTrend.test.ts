import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { UsageHistoryEntry } from "../api/generated";
import type { UsageSummary } from "../types";
import { monthEngagement, monthTrend, oldestFirst } from "./usageTrend";

const NOW = "2026-12-10T15:00:00Z";

const summary = (used: number, limit = 1_000_000): UsageSummary => ({
  user_id: "ada",
  plan_type: "pro",
  primary_feature: "chat",
  last_updated: NOW,
  features: {
    chat: {
      title: "Chat",
      description: "",
      upgrade: { day: 0, month: 0 },
      periods: {
        month: {
          used,
          limit,
          percentage: 0,
          remaining: 0,
          reset_time: "2027-01-01T00:00:00Z",
        },
      },
    },
  },
});

const snapshot = (
  date: string,
  { day, month }: { day?: number; month?: number },
): UsageHistoryEntry => {
  const period = (used: number | undefined) =>
    used === undefined ? undefined : { used, limit: 0, percentage: 0 };
  return {
    date,
    plan_type: "pro",
    features: {
      chat: {
        title: "Chat",
        periods: JSON.parse(
          JSON.stringify({ day: period(day), month: period(month) }),
        ),
      },
    },
  };
};

beforeEach(() => vi.useFakeTimers({ now: new Date(NOW) }));
afterEach(() => vi.useRealTimers());

// Newest first, as the server sends it; the 5th was saved twice, and one is last month's.
const HISTORY = oldestFirst([
  snapshot("2026-12-08T10:00:00Z", { day: 10, month: 40 }),
  snapshot("2026-12-05T22:00:00Z", { day: 20, month: 30 }),
  snapshot("2026-12-05T09:00:00Z", { day: 4, month: 14 }),
  snapshot("2026-12-03T09:00:00Z", { day: 0, month: 10 }),
  snapshot("2026-11-30T09:00:00Z", { day: 90, month: 900 }),
]);

describe("this month's messages", () => {
  it("counts each day once, by its last reading, over the days so far", () => {
    expect(monthEngagement(HISTORY, summary(50))).toEqual({
      dailyAvg: 3,
      activeDays: 2,
      elapsedDays: 10,
    });
  });

  it("says how far into the month it is before there is any history", () => {
    expect(monthEngagement([], summary(0))).toEqual({
      dailyAvg: 0,
      activeDays: 0,
      elapsedDays: 10,
    });
  });
});

describe("where the month is heading", () => {
  it("goes on from today's live count at the pace so far", () => {
    const trend = monthTrend(HISTORY, summary(50));
    expect(trend?.rows.slice(0, 5)).toEqual([
      { dom: 3, actual: 10, projected: null },
      { dom: 5, actual: 30, projected: null },
      { dom: 8, actual: 40, projected: null },
      { dom: 10, actual: 50, projected: 50 },
      { dom: 11, actual: null, projected: 55 },
    ]);
    expect(trend?.rows.at(-1)).toEqual({
      dom: 31,
      actual: null,
      projected: 155,
    });
    expect(trend).toMatchObject({
      monthName: "Dec",
      showLimit: false,
      runOutDom: null,
      isEmpty: false,
    });
  });

  it("never falls when the live count was reset below what was already sent", () => {
    const today = monthTrend(HISTORY, summary(2))?.rows.find(
      ({ dom }) => dom === 10,
    );
    expect(today?.actual).toBe(40);
  });

  it("names the day a limit within reach is met", () => {
    expect(monthTrend(HISTORY, summary(50, 100))).toMatchObject({
      showLimit: true,
      runOutDom: 20,
      daysLeft: 10,
    });
  });

  it("has nothing to draw in a month with nothing sent", () => {
    expect(monthTrend([], summary(0))?.isEmpty).toBe(true);
  });
});
