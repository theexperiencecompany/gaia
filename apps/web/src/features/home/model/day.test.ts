import { describe, expect, it } from "vitest";

import {
  clockOf,
  type DayEvent,
  eventsOf,
  hourName,
  lasting,
  placeEvents,
} from "@/features/home/model/day";
import type { GoogleCalendarEvent } from "@/types/features/calendarTypes";

const NOW = new Date(2027, 0, 6, 10, 30);
const at = (day: number, hour: number, minute = 0) =>
  new Date(2027, 0, day, hour, minute).toISOString();

const event = (
  id: string,
  starts?: string,
  ends?: string,
  more: Partial<GoogleCalendarEvent> = {},
) =>
  ({
    id,
    summary: id,
    status: "confirmed",
    start: { dateTime: starts },
    end: { dateTime: ends },
    ...more,
  }) as GoogleCalendarEvent;

describe("eventsOf", () => {
  it("keeps what happens today at a time, cut at midnight", () => {
    const events = eventsOf(
      [
        event("standup", at(6, 9), at(6, 9, 30)),
        event("flight", at(5, 23), at(6, 1)),
        event("party", at(6, 22), at(7, 2)),
        event("yesterday", at(5, 9), at(5, 10)),
        event("tomorrow", at(7, 9), at(7, 10)),
        event("birthday"),
        event("off", at(6, 12), at(6, 13), { status: "cancelled" }),
        event("", at(6, 14), at(6, 15)),
      ],
      [],
      NOW,
    );
    expect(
      events.map(({ title, from, until }) => [title, from, until]),
    ).toEqual([
      ["standup", 540, 570],
      ["flight", 0, 60],
      ["party", 1320, 1440],
      ["Busy", 840, 900],
    ]);
  });
});

describe("placeEvents", () => {
  const block = (id: string, from: number, until: number): DayEvent => ({
    id,
    title: id,
    from,
    until,
    color: "#00bbff",
  });

  it("puts overlapping events side by side and leaves the rest whole", () => {
    const placed = placeEvents([
      block("alone", 800, 830),
      block("a", 540, 600),
      block("b", 570, 630),
      block("c", 600, 660),
    ]);
    expect(
      placed.map(({ event: { id }, column, columns }) => [id, column, columns]),
    ).toEqual([
      ["a", 0, 2],
      ["b", 1, 2],
      ["c", 0, 2],
      ["alone", 0, 1],
    ]);
  });
});

it("says times the way a clock does", () => {
  expect([lasting(36), lasting(120), lasting(156)]).toEqual([
    "36 min",
    "2 h",
    "2 h 36 min",
  ]);
  expect([clockOf(545), clockOf(0), clockOf(780)]).toEqual([
    "9:05",
    "12:00",
    "1:00",
  ]);
  expect([hourName(0), hourName(12), hourName(21)]).toEqual([
    "12 AM",
    "12 PM",
    "9 PM",
  ]);
});
