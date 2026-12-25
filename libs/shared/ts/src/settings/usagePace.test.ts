import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { usagePace } from "./usagePace";

const noon = "2026-12-10T12:00:00Z";
const midnight = "2026-12-11T00:00:00Z";

beforeEach(() => vi.useFakeTimers({ now: new Date(noon) }));
afterEach(() => vi.useRealTimers());

it("marks where an even day would be, and warns when it runs out early", () => {
  expect(usagePace(40, midnight, "day")).toEqual({
    pace: 50,
    showPace: true,
    willExceed: false,
  });
  expect(usagePace(50, midnight, "day").willExceed).toBe(true);
});

it("no longer warns once it has run out", () => {
  expect(usagePace(100, midnight, "day").willExceed).toBe(false);
});

it("projects nothing from the first minutes", () => {
  vi.setSystemTime("2026-12-10T00:20:00Z");
  expect(usagePace(5, midnight, "day")).toMatchObject({
    showPace: false,
    willExceed: false,
  });
});

it("measures a month from the same day of the last one, clamped to its length", () => {
  vi.setSystemTime("2027-03-01T00:00:00Z");
  // Opened on Feb 28: one day of thirty-one.
  expect(usagePace(0, "2027-03-31T00:00:00Z", "month").pace).toBeCloseTo(
    100 / 31,
  );
});

it("knows no pace without a reset time", () => {
  expect(usagePace(80, undefined, "day")).toEqual({
    pace: 0,
    showPace: false,
    willExceed: false,
  });
});
