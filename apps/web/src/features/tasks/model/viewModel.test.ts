import type { TaskFailure } from "@shared/api/generated";
import { describe, expect, it } from "vitest";

import type { Task } from "@/features/tasks/model/taskModel.types";
import { DEFAULT_VIEW, listed } from "@/features/tasks/model/viewModel";

const task = (id: string, fields: Partial<Task> = {}): Task =>
  ({
    id,
    title: id,
    state: "open",
    when: { kind: "anytime" },
    ...fields,
  }) as Task;

const daily = { kind: "schedule" } as Task["when"];
const idsOf = (tasks: Task[]) => tasks.map(({ id }) => id);

describe("listed", () => {
  it("puts dated ones first, today's finished ones after the open ones, and repeats last", () => {
    const rows = listed(
      [
        task("repeats", { state: "standing", when: daily }),
        task("done today", { state: "done", isDoneToday: true }),
        task("undated"),
        task("dated", { when: { kind: "at", order: 1 } as Task["when"] }),
        task("done before", { state: "done" }),
      ],
      DEFAULT_VIEW,
    );
    expect(idsOf(rows.dated)).toEqual(["dated"]);
    expect(idsOf(rows.undated)).toEqual(["undated", "done today"]);
    expect(idsOf(rows.repeating)).toEqual(["repeats"]);
  });

  it("puts what did not work on top, a repeat too, until it needs no look any more", () => {
    const broken = (fields: Partial<TaskFailure>) => ({
      state: "standing" as const,
      when: daily,
      failure: {
        is_unseen: true,
        after: "tries_again",
        ...fields,
      } as TaskFailure,
    });
    const rows = listed(
      [
        task("dated", { when: { kind: "at", order: 1 } as Task["when"] }),
        task("new", broken({})),
        task("seen, tries again", broken({ is_unseen: false })),
        task("seen, stopped", broken({ is_unseen: false, after: "stopped" })),
      ],
      DEFAULT_VIEW,
    );
    expect(idsOf(rows.dated)).toEqual(["new", "seen, stopped", "dated"]);
    expect(idsOf(rows.repeating)).toEqual(["seen, tries again"]);
  });

  it("hides repeats you switched off only while others run", () => {
    const off = task("off", { state: "paused", when: daily });
    const on = task("on", { state: "standing", when: daily });
    const view = { ...DEFAULT_VIEW, showOff: false };
    expect(idsOf(listed([off, on], view).repeating)).toEqual(["on"]);
    expect(idsOf(listed([off], view).repeating)).toEqual(["off"]);
    expect(
      idsOf(listed([off, on], { ...view, showOff: true }).repeating),
    ).toEqual(["on", "off"]);
  });
});
