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

  it("says when a repeating task comes round again, by its next day", () => {
    const nextRun = new Date(2026, 11, 28, 9).toISOString();
    expect(
      standingOf(task({ state: "standing", when: repeat, nextRun })).text,
    ).toBe("works on this again Monday");
  });

  it("keeps the capital of a month and of a name inside the sentence", () => {
    const when = { kind: "at", label: "Jan 6, 9 AM" } as Task["when"];
    expect(standingOf(task({ state: "scheduled", when })).text).toBe(
      "starts Jan 6, 9 AM",
    );
    expect(
      standingOf(task({ state: "waiting", waitingFor: "Dana to sign" })).text,
    ).toBe("is waiting for Dana to sign");
  });

  it("says when it asks you again what you put off", () => {
    const asksAgainAt = new Date(2026, 11, 26, 20).toISOString();
    expect(
      standingOf(task({ state: "standing", isOnDemand: true, asksAgainAt }))
        .text,
    ).toBe("asks you again at 8:00 PM");
  });

  it("says a task you switched off waits for you, whatever its schedule", () => {
    expect(standingOf(task({ state: "paused", when: repeat })).text).toBe(
      "waits until you resume this",
    );
  });
});
