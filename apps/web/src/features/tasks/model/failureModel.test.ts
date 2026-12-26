import type { TaskFailure } from "@shared/api/generated";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  failedDay,
  failedLine,
  whatIsNext,
} from "@/features/tasks/model/failureModel";

/** A Wednesday, in whatever zone the test runs in. */
const local = (day: number, hour: number, minute = 0) =>
  new Date(2027, 0, day, hour, minute).toISOString();
const failure = (fields: Partial<TaskFailure>): TaskFailure => ({
  run_id: "r",
  at: local(6, 9, 2),
  why: "Google Sheets didn't answer.",
  after: "stopped",
  after_at: null,
  may_be_half_done: false,
  is_unseen: true,
  ...fields,
});

beforeEach(() => {
  vi.useFakeTimers({ now: new Date(2027, 0, 6, 9, 30) });
});
afterEach(() => vi.useRealTimers());

describe("a failed task in words", () => {
  it.each([
    [{}, "Didn't work at 9:02 AM. Google Sheets didn't answer."],
    [{ why: null }, "Didn't work at 9:02 AM."],
    [{ at: local(5, 9), why: null }, "Didn't work yesterday."],
    [{ at: local(4, 9), why: null }, "Didn't work on Monday."],
    [
      { at: new Date(2026, 11, 2, 9).toISOString(), why: null },
      "Didn't work on Dec 2.",
    ],
  ])(
    "says when and why, and only when with nothing known: %o",
    (fields, line) => {
      expect(failedLine(failure(fields))).toBe(line);
    },
  );

  it("names the day on its page", () => {
    expect(failedDay(failure({}))).toBe("Didn't work today");
    expect(failedDay(failure({ at: local(5, 9) }))).toBe(
      "Didn't work yesterday",
    );
  });

  it.each([
    [
      { after: "tries_again", after_at: local(6, 10, 2) },
      "I try again by myself at 10:02 AM.",
    ],
    [
      { after: "tries_again", after_at: local(7, 1) },
      "I try again by myself tomorrow at 1:00 AM.",
    ],
    [
      { after: "comes_round", after_at: local(11, 9) },
      "I do this again on Monday at 9:00 AM.",
    ],
    [{ after: "when_it_happens" }, "I start again the next time it happens."],
    [{}, "I stopped here. Try again, or tell me in the chat what to change."],
    [
      { may_be_half_done: true },
      "Part of it may already be done, so I didn't start over. Look in the chat before you try again.",
    ],
    [
      {
        may_be_half_done: true,
        after: "comes_round",
        after_at: local(11, 9),
      },
      "Part of it may already be done, so I didn't start over. I do this again on Monday at 9:00 AM.",
    ],
  ] as [Partial<TaskFailure>, string][])(
    "promises only what is planned: %o",
    (fields, said) => {
      expect(whatIsNext(failure(fields))).toBe(said);
    },
  );
});
