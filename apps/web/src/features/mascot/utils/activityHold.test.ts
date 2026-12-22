import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { createActivityHold } from "./activityHold";
import type { MascotState } from "./mascotState";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

function watched() {
  const seen: MascotState[] = [];
  const hold = createActivityHold(({ state }) => seen.push(state));
  return { seen, set: (state: MascotState) => hold.set({ state }), hold };
}

it("holds an act long enough to read and skips the ones that came and went", () => {
  const { seen, set } = watched();
  set("searching");
  vi.advanceTimersByTime(100);
  set("email");
  vi.advanceTimersByTime(100);
  set("weather");
  expect(seen).toEqual(["searching"]);

  vi.advanceTimersByTime(1000);
  expect(seen).toEqual(["searching", "weather"]);
});

it.each(["needsYou", "done", "stuck"] as const)("shows %s at once", (state) => {
  const { seen, set } = watched();
  set("searching");
  set(state);
  expect(seen).toEqual(["searching", state]);
});

it("settles after an ending, unless the next turn has begun", () => {
  const { seen, set } = watched();
  set("done");
  vi.advanceTimersByTime(3500);
  expect(seen).toEqual(["done", "idle"]);

  set("done");
  vi.advanceTimersByTime(2000);
  set("thinking");
  vi.advanceTimersByTime(10_000);
  expect(seen).toEqual(["done", "idle", "done", "thinking"]);
});

it("shows nothing more once stopped", () => {
  const { seen, set, hold } = watched();
  set("searching");
  set("email");
  hold.stop();
  vi.advanceTimersByTime(5000);
  expect(seen).toEqual(["searching"]);
});
