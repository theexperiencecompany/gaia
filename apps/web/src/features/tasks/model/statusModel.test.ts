import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { standingOf } from "@/features/tasks/model/statusModel";
import type { Task } from "@/features/tasks/model/taskModel.types";

const task = (fields: Partial<Task>): Task =>
  ({
    assignee: "gaia",
    when: { kind: "anytime" },
    apps: [],
    ...fields,
  }) as Task;

const repeat = { kind: "schedule", label: "Mondays, 9 AM" } as Task["when"];

describe("standingOf", () => {
  beforeEach(() => vi.useFakeTimers({ now: new Date(2026, 11, 26, 12) }));
  afterEach(() => vi.useRealTimers());

  it("says when a repeating task comes round again, by its day and hour", () => {
    const nextRun = new Date(2026, 11, 28, 9).toISOString();
    expect(
      standingOf(task({ state: "standing", when: repeat, nextRun })).text,
    ).toBe("Next time: Monday at 9:00 AM");
  });

  it("keeps the capital of a month and of a name", () => {
    const when = { kind: "at", label: "Jan 6, 9 AM" } as Task["when"];
    expect(standingOf(task({ state: "scheduled", when })).text).toBe(
      "Starts Jan 6, 9 AM",
    );
    expect(
      standingOf(task({ state: "waiting", waitingFor: "Dana to sign" })).text,
    ).toBe("Waiting for Dana to sign");
  });

  it("says when it asks you again what you put off", () => {
    const asksAgainAt = new Date(2026, 11, 26, 20).toISOString();
    expect(
      standingOf(task({ state: "standing", isOnDemand: true, asksAgainAt }))
        .text,
    ).toBe("Asks you again at 8:00 PM");
  });

  it("says what in an app starts it, and what narrows that down", () => {
    const when = {
      kind: "event",
      label: "New emails",
      condition: "From my landlord",
    } as Task["when"];
    expect(standingOf(task({ state: "standing", when }))).toEqual({
      text: "Starts on new emails",
      detail: "Only if: from my landlord",
    });
  });

  it("says a task you switched off does nothing, whatever its schedule", () => {
    expect(standingOf(task({ state: "paused", when: repeat }))).toEqual({
      text: "Paused",
      detail: "Nothing happens until you resume it",
    });
  });
});
