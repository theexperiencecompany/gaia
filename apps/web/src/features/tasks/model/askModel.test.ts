import type { AskFact } from "@shared/api/generated";
import { addDays, format } from "date-fns";
import { describe, expect, it } from "vitest";

import {
  type AskingTask,
  cutAtFacts,
  dueWords,
  groupsOf,
} from "@/features/tasks/model/askModel";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { NO_WHEN, onDate } from "@/features/tasks/model/whenModel";

const fact = (text: string): AskFact => ({
  text,
  said: `They said ${text}`,
  said_by: "Dana",
  is_own: false,
  said_at: null,
});

const due = (days: number, time?: string) =>
  ({
    when: onDate(addDays(new Date(), days), time),
    others: [],
  }) as unknown as Task;

const asking = (id: string, group: string, days?: number) =>
  ({
    id,
    ask: { group },
    when: days === undefined ? NO_WHEN : due(days).when,
    others: [],
  }) as unknown as AskingTask;

describe("cutAtFacts", () => {
  it("keeps every word and marks only the facts", () => {
    const text = "You paid $72,000 last year, and it allows 10% more.";
    const parts = cutAtFacts(text, [fact("10% more"), fact("$72,000")]);
    expect(parts.map((part) => part.text).join("")).toBe(text);
    expect(parts.filter((part) => part.fact).map((part) => part.text)).toEqual([
      "$72,000",
      "10% more",
    ]);
  });

  it("finds a fact whatever its case and leaves out one that is not there", () => {
    const parts = cutAtFacts("Thursday at 3 works", [
      fact("thursday"),
      fact("$9"),
    ]);
    expect(parts).toEqual([
      { text: "Thursday", fact: fact("thursday") },
      { text: " at 3 works" },
    ]);
  });

  it("gives words two facts share to one of them", () => {
    const parts = cutAtFacts("10% more", [fact("10% more"), fact("10%")]);
    expect(parts.map((part) => part.text)).toEqual(["10% more"]);
  });
});

describe("groupsOf", () => {
  it("puts what to decide first, the nearest deadline on top, and hides empty groups", () => {
    const groups = groupsOf([
      asking("later", "reply", 5),
      asking("undated", "reply"),
      asking("choice", "decide"),
      asking("soon", "reply", 1),
    ]);
    expect(
      groups.map(({ title, tasks }) => [title, tasks.map((task) => task.id)]),
    ).toEqual([
      ["Decide", ["choice"]],
      ["Reply", ["soon", "later", "undated"]],
    ]);
  });
});

describe("dueWords", () => {
  it("says the day the way a person would", () => {
    expect(dueWords(due(0, "12:00"))).toEqual({
      text: "Today by 12 PM",
      isPressing: true,
    });
    expect(dueWords(due(0))?.text).toBe("Today");
    expect(dueWords(due(1))?.text).toBe("By tomorrow");
    expect(dueWords(due(3))?.text).toBe(
      `By ${format(addDays(new Date(), 3), "EEEE")}`,
    );
    expect(dueWords(due(40))?.text).toBe(
      `By ${format(addDays(new Date(), 40), "MMMM d")}`,
    );
    expect(dueWords(due(-2))).toEqual({ text: "Overdue", isPressing: true });
    expect(dueWords(asking("none", "reply"))).toBeUndefined();
  });
});
