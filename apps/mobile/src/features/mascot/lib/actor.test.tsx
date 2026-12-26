import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { createActor } from "./actor";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

function watched() {
  const actor = createActor();
  const seen: string[] = [];
  actor.subscribe(() => {
    const { state, mood } = actor.current().activity;
    seen.push(mood ?? state);
  });
  return { actor, seen };
}

it("cuts a reaction short when the person does the next thing", () => {
  const { actor, seen } = watched();
  actor.react({ state: "email", ms: 1700 });
  vi.advanceTimersByTime(200);
  actor.react({ mood: "curious", ms: 500 });
  vi.advanceTimersByTime(5000);
  expect(seen).toEqual(["email", "curious", "idle"]);
});

it("goes back to what this screen does, looking ahead again", () => {
  const { actor } = watched();
  actor.settleInto({ state: "email" });
  actor.lookAt({ x: -1, y: 0.5 });
  actor.react({ mood: "wink", ms: 500 });
  expect(actor.current().gaze.x).toBe(-1);

  vi.advanceTimersByTime(500);
  expect(actor.current()).toEqual({
    activity: { state: "email" },
    gaze: { x: 0, y: 0 },
  });
});

it("finishes a reaction before it settles into the next screen", () => {
  const { actor, seen } = watched();
  actor.react({ mood: "beam", ms: 420 });
  actor.settleInto({ state: "email" });
  expect(seen).toEqual(["beam"]);
  vi.advanceTimersByTime(420);
  expect(seen).toEqual(["beam", "email"]);
});

it("plays several in a row", () => {
  const { actor, seen } = watched();
  actor.react({ state: "connecting", ms: 1300 }, { state: "done", ms: 1400 });
  vi.advanceTimersByTime(1300);
  expect(seen).toEqual(["connecting", "done"]);
  vi.advanceTimersByTime(1400);
  expect(seen).toEqual(["connecting", "done", "idle"]);
});

it("answers a burst of touches with the last one, and leaves nothing waiting", () => {
  const { actor, seen } = watched();
  for (let nth = 1; nth <= 12; nth++) {
    actor.react({ mood: `touch ${nth}`, ms: 600 }, { mood: "beam", ms: 400 });
    vi.advanceTimersByTime(80);
  }
  expect(seen.at(-1)).toBe("touch 12");
  expect(vi.getTimerCount()).toBe(1);
  vi.advanceTimersByTime(10_000);
  expect(seen.slice(11)).toEqual(["touch 12", "beam", "idle"]);
  expect(vi.getTimerCount()).toBe(0);
});
