import type { AskFact } from "@shared/api/generated";
import { addDays, format, set } from "date-fns";
import { describe, expect, it } from "vitest";

import {
  cutAtFacts,
  dueWords,
  groupsOf,
  lineOf,
  noticesOf,
  wordsOf,
} from "@/features/tasks/model/askModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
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

const asking = (
  id: string,
  group: string,
  days?: number,
  body = "Hi. ".repeat(80),
) =>
  ({
    id,
    ask: { group, problem: null, draft: { body } },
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
      groups.map(({ title, items }) => [title, items.map((item) => item.id)]),
    ).toEqual([
      ["Decide", ["choice"]],
      ["Reply", ["soon", "later", "undated"]],
    ]);
  });
});

describe("lineOf", () => {
  it("says what came up before the question only while both fit a line", () => {
    const question = "Check them?";
    const short = "10 emails are ready to send.";
    expect(lineOf({ about: "", happened: short, question })).toBe(
      `${short} ${question}`,
    );
    const long = "I looked through your calendar and found no dates for it.";
    expect(lineOf({ about: "", happened: long, question })).toBe(question);
    expect(lineOf({ about: "", question })).toBe(question);
  });
});

describe("wordsOf", () => {
  const saying = (ask: Partial<AskingTask["ask"]>) =>
    wordsOf({ title: "The plan", ask: { mails: [], ...ask } } as AskingTask);

  it("does not say the task's own name again under it", () => {
    const words = saying({
      happened: "“The plan” needs Notion, which isn't connected.",
      prompt: "Connect Notion?",
    });
    expect(words).toEqual({
      about: "The plan",
      happened: "This needs Notion, which isn't connected.",
      question: "Connect Notion?",
    });
  });

  it("leads with what somebody wants, and with the task's name when it is yours", () => {
    const happened = "Dana wants $84,960.";
    const prompt = "Ask for less?";
    const draft = { body: "Hi" } as AskingTask["ask"]["draft"];
    expect(saying({ happened, prompt, draft })).toEqual({
      about: "Dana wants $84,960",
      question: prompt,
    });
    expect(saying({ happened, prompt })).toEqual({
      about: "The plan",
      happened,
      question: prompt,
    });
    expect(saying({ happened: null, prompt })).toEqual({
      about: "The plan",
      question: prompt,
    });
  });

  it("says in the list which mail reached nobody, however long the question is", () => {
    const happened = "4 went out. Jonas's came back.";
    const words = saying({
      happened,
      prompt: "Send it to jonas.weber@erstmarkt.example?",
      mails: [{ fate: "returned" }] as AskingTask["ask"]["mails"],
    });
    expect(lineOf(words)).toBe(happened);
  });

  it("keeps the stop that ends an abbreviation", () => {
    const draft = { body: "Hi" } as AskingTask["ask"]["draft"];
    expect(
      saying({ happened: "Maya can talk at 3 p.m.", prompt: "OK?", draft })
        .about,
    ).toBe("Maya can talk at 3 p.m.");
  });
});

describe("short replies", () => {
  const short = (id: string, group = "reply") =>
    asking(id, group, undefined, "Yes, at 10.");
  const replies = (tasks: AskingTask[]) =>
    groupsOf(tasks).flatMap((group) => group.items.map((item) => item.id));

  it("stand together on the last line under Reply once there are three", () => {
    const long = asking("long", "reply");
    expect(replies([short("a"), long, short("b"), short("c")])).toEqual([
      "long",
      "quick-replies",
    ]);
    expect(replies([short("a"), short("b"), long])).toEqual(["a", "b", "long"]);
  });

  it("never take in one that binds you, follows up, is due, explained, or did not go out before", () => {
    const but = (id: string, ask: Partial<AskingTask["ask"]>) => {
      const task = short(id);
      return { ...task, ask: { ...task.ask, ...ask } };
    };
    expect(
      replies([
        short("deal", "decide"),
        short("nudge", "follow_up"),
        but("refused", { problem: "Gmail didn't send this." }),
        but("explained", { because: "You paid $72,000 last year." }),
        asking("due", "reply", 3, "Yes, at 10."),
        short("a"),
        short("b"),
      ]),
    ).toEqual(["deal", "due", "refused", "explained", "a", "b", "nudge"]);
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

describe("a question with a time limit of its own", () => {
  const until = (id: string, hours: number, days = 0) => {
    const at = set(addDays(new Date(), days), { hours, minutes: 45 });
    const task = asking(id, "decide");
    return { ...task, ask: { ...task.ask, answer_by: at.toISOString() } };
  };

  it("says until when it can be answered, with the hour", () => {
    expect(dueWords(until("q", 18))).toEqual({
      text: "Today by 6:45 PM",
      isPressing: true,
    });
    expect(dueWords(until("q", 9, 1))?.text).toBe("By tomorrow, 9:45 AM");
  });

  it("stands above what can wait", () => {
    const [{ items }] = groupsOf([
      asking("undated", "decide"),
      asking("friday", "decide", 3),
      until("tonight", 23),
    ]);
    expect(items.map(({ id }) => id)).toEqual(["tonight", "friday", "undated"]);
  });
});

describe("noticesOf", () => {
  it("says what went wrong before when it is due", () => {
    const task = asking("refused", "reply", 0);
    const problem = "Gmail refused it: the address doesn't exist.";
    expect(
      noticesOf({ ...task, ask: { ...task.ask, problem } }).map(
        ({ kind, text }) => [kind, text],
      ),
    ).toEqual([
      ["problem", problem],
      ["due", "Today"],
    ]);
    expect(noticesOf(asking("plain", "reply"))).toEqual([]);
  });
});
