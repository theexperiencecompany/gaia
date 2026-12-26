import { format } from "date-fns";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  firstTimes,
  fromCron,
  onSchedule,
} from "@/features/tasks/model/whenModel";

const FRIDAY_5PM = "0 17 * * 5";

/** Friday January 15, 2027, in the morning. */
beforeEach(() => {
  vi.useFakeTimers({ now: new Date(2027, 0, 15, 10, 0) });
});
afterEach(() => {
  vi.useRealTimers();
});

describe("a repeat that skips weeks", () => {
  it.each([
    [FRIDAY_5PM, 2, "Every other Friday, 5 PM"],
    [FRIDAY_5PM, 3, "Every 3 weeks on Friday, 5 PM"],
    ["0 8 * * 2,4", 2, "Every other week on Tue, Thu, 8 AM"],
    ["0 8 * * 1-5", 2, "Every other week on weekdays, 8 AM"],
    ["0 8 * * 0-6", 2, "Every other week, every day, 8 AM"],
    ["0 9,17 * * 1", 2, "Mondays, 9 AM and 5 PM, every other week"],
  ])("%s every %i weeks reads %s", (cron, everyWeeks, label) => {
    expect(onSchedule(cron, undefined, { everyWeeks }).label).toBe(label);
  });

  it("comes in the week its count lands on", () => {
    const next = (weeksFrom: string) =>
      onSchedule(FRIDAY_5PM, undefined, { everyWeeks: 2, weeksFrom }).order;
    expect(next("2027-01-11")).toBe(0);
    expect(next("2027-01-04")).toBe(7);
  });

  it("forgets the weeks once it is no longer weekly", () => {
    const monthly = onSchedule("0 17 1 * *", undefined, {
      everyWeeks: 2,
      weeksFrom: "2027-01-11",
    });
    expect(monthly.everyWeeks).toBeUndefined();
    expect(monthly.weeksFrom).toBeUndefined();
  });

  it.each([
    [FRIDAY_5PM, ["Jan 15", "Jan 22"]],
    ["0 9 * * 5", ["Jan 22", "Jan 29"]],
    ["0 9 * * 0", ["Jan 17", "Jan 24"]],
  ])("%s offers the first time in each week", (cron, days) => {
    const repeat = fromCron(cron);
    expect(repeat).not.toBeNull();
    if (!repeat) return;
    expect(firstTimes(repeat, 2).map((day) => format(day, "MMM d"))).toEqual(
      days,
    );
  });
});

describe("months evenly apart", () => {
  it.each([
    ["0 9 1 1,4,7,10 *", "Every 3 months on the 1st, 9 AM"],
    ["0 9 14 3 *", "Every year on Mar 14, 9 AM"],
    ["0 9 1 1,2,7 *", "Custom schedule"],
  ])("%s reads %s", (cron, label) => {
    expect(onSchedule(cron).label).toBe(label);
  });
});
