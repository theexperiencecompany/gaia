/**
 * The /demo day: the picked pains play in clock order, always opened by the
 * briefing, and the time-saved figure counts only what has been shown.
 */
import { describe, expect, it } from "vitest";

import { DAY_MOMENTS } from "@/features/demo/constants/dayMoments";
import {
  buildDay,
  clockLabel,
  formatWeekly,
  minutesReached,
} from "@/features/demo/utils/buildDay";

describe("buildDay", () => {
  it("opens with the briefing and plays the picks in clock order", () => {
    const day = buildDay(["tools", "inbox"]);

    expect(day.moments.map((m) => m.need)).toEqual([
      "mornings",
      "inbox",
      "tools",
    ]);
    expect(day.messages[0].divider).toBe(clockLabel(DAY_MOMENTS.mornings.time));
  });

  it("does not repeat the briefing when it was picked", () => {
    const day = buildDay(["mornings"]);

    expect(day.moments).toHaveLength(1);
    expect(day.weeklyMinutes).toBe(DAY_MOMENTS.mornings.minutesPerWeek);
  });

  it("counts a moment's minutes only once its first message is on screen", () => {
    const day = buildDay(["inbox"]);
    const inbox = day.moments[1];

    expect(minutesReached(day.moments, inbox.startsAt)).toBe(
      DAY_MOMENTS.mornings.minutesPerWeek,
    );
    expect(minutesReached(day.moments, inbox.startsAt + 1)).toBe(
      day.weeklyMinutes,
    );
  });
});

describe("labels", () => {
  it.each([
    ["07:45", "7:45 AM"],
    ["12:15", "12:15 PM"],
    ["19:00", "7:00 PM"],
  ])("clock %s reads %s", (time, label) => {
    expect(clockLabel(time)).toBe(label);
  });

  it.each([
    [45, "45 minutes"],
    [60, "1 hour"],
    [225, "4 hours"],
    [195, "3.5 hours"],
  ])("%i minutes a week reads %s", (minutes, label) => {
    expect(formatWeekly(minutes)).toBe(label);
  });
});
