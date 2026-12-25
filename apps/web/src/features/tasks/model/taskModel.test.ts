import { describe, expect, it } from "vitest";

import { isListed, isYours } from "@/features/tasks/model/taskModel";
import type { Task } from "@/features/tasks/model/taskModel.types";

const task = (fields: Partial<Task>): Task =>
  ({ assignee: "gaia", flags: [], ...fields }) as Task;

describe("isYours", () => {
  it("holds for your own to-dos and for mail only you can act on", () => {
    expect(isYours(task({ assignee: "you" }))).toBe(true);
    expect(isYours(task({ flags: ["action_needed"] }))).toBe(true);
  });

  it("leaves what GAIA waits for or works on with GAIA", () => {
    expect(isYours(task({}))).toBe(false);
    expect(isYours(task({ flags: ["waiting_for_reply"] }))).toBe(false);
    // On its way out: the reply was sent a moment ago.
    expect(isYours(task({ flags: ["needs_reply"] }))).toBe(false);
  });

  it("is not said twice of something that already asks you", () => {
    const ask = { kind: "question" } as Task["ask"];
    expect(isYours(task({ flags: ["action_needed"], ask }))).toBe(false);
  });
});

describe("isListed", () => {
  it("finds an invoice inside the inbox desk, and leaves other subtasks in their parent", () => {
    const inside = { parentId: "desk" };
    expect(isListed(task({ ...inside, flags: ["action_needed"] }))).toBe(true);
    expect(isListed(task({ ...inside, flags: ["waiting_for_reply"] }))).toBe(
      false,
    );
    expect(isListed(task({ ...inside, assignee: "you" }))).toBe(false);
    expect(isListed(task({}))).toBe(true);
  });
});
