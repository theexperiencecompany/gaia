import { describe, expect, it } from "vitest";
import { readSentence } from "@/features/tasks/model/sentenceModel";
import type { TaskWhen } from "@/features/tasks/model/taskModel.types";

/** A Friday evening. */
const NOW = new Date(2026, 11, 25, 20, 0);

function whenOf(when: TaskWhen): string {
  if (when.kind === "at")
    return [when.date, when.time].filter(Boolean).join(" ");
  return when.cron ?? when.kind;
}

const read = (sentence: string) => {
  const { title, assignee, when } = readSentence(sentence, { now: NOW });
  return [assignee, whenOf(when), title];
};

describe("a repeat", () => {
  it.each([
    [
      "Every weekday at 8am, summarize my unread email",
      "gaia",
      "0 8 * * 1-5",
      "Summarize my unread email",
    ],
    [
      "Send the report on the 1st of every month",
      "gaia",
      "0 9 1 * *",
      "Send the report",
    ],
    [
      "Every month on the 15th at noon, check my invoices",
      "gaia",
      "0 12 15 * *",
      "Check my invoices",
    ],
    [
      "Every Monday and Thursday, triage my inbox",
      "gaia",
      "0 9 * * 1,4",
      "Triage my inbox",
    ],
    [
      "On Fridays send Sam the numbers",
      "gaia",
      "0 9 * * 5",
      "Send Sam the numbers",
    ],
    [
      "Every week on Tuesday, review my calendar",
      "gaia",
      "0 9 * * 2",
      "Review my calendar",
    ],
    [
      "Every evening at 7 write my journal prompt",
      "gaia",
      "0 19 * * *",
      "Write my journal prompt",
    ],
    ["Every Sunday evening plan my week", "gaia", "0 18 * * 0", "Plan my week"],
    ["Check the build every 2 hours", "gaia", "0 */2 * * *", "Check the build"],
    [
      "Every weekend find something fun to do",
      "gaia",
      "0 9 * * 0,6",
      "Find something fun to do",
    ],
  ])("%s", (sentence, ...expected) => {
    expect(read(sentence)).toEqual(expected);
  });

  it.each([
    ["Pay rent on the 1st of every month", "0 9 1 * *", "Pay rent"],
    ["Water the plants every 3 days", "0 9 */3 * *", "Water the plants"],
    [
      "Remind me every day at 9pm to take my pills",
      "0 21 * * *",
      "Take my pills",
    ],
  ])("%s: a chore stays yours", (sentence, ...expected) => {
    expect(read(sentence)).toEqual(["you", ...expected]);
  });

  it.each([
    [
      "Send the newsletter every 2 weeks",
      "0 9 * * 1",
      2,
      "Send the newsletter",
    ],
    [
      "Every other Friday at 5pm, send Sam the payroll numbers",
      "0 17 * * 5",
      2,
      "Send Sam the payroll numbers",
    ],
    [
      "Every three weeks on Tuesday and Thursday morning, summarize my inbox",
      "0 8 * * 2,4",
      3,
      "Summarize my inbox",
    ],
  ])("%s: skips the weeks between", (sentence, cron, weeks, title) => {
    const { when, title: said } = readSentence(sentence, { now: NOW });
    expect([when.cron, when.everyWeeks, said]).toEqual([cron, weeks, title]);
  });

  it("keeps months that come evenly, from the next one", () => {
    expect(read("Every 3 months, send the board the numbers")).toEqual([
      "gaia",
      "0 9 1 1,4,7,10 *",
      "Send the board the numbers",
    ]);
  });

  it("comes back every year on its date", () => {
    expect(read("Every year on March 14, send mom flowers")).toEqual([
      "gaia",
      "0 9 14 3 *",
      "Send mom flowers",
    ]);
  });

  it("leaves a rhythm no schedule can hold in the words", () => {
    expect(read("Send the newsletter every 5 months")).toEqual([
      "gaia",
      "anytime",
      "Send the newsletter every 5 months",
    ]);
  });
});

describe("a date GAIA waits for", () => {
  it.each([
    ["Send mom flowers on May 3rd", "2027-05-03", "Send mom flowers"],
    [
      "Tomorrow at 9am send Sam the report",
      "2026-12-26 09:00",
      "Send Sam the report",
    ],
    [
      "Send Sam the invoice on Monday with the new logo",
      "2026-12-28",
      "Send Sam the invoice with the new logo",
    ],
    ["On Monday book a table for two", "2026-12-28", "Book a table for two"],
  ])("%s", (sentence, ...expected) => {
    expect(read(sentence)).toEqual(["gaia", ...expected]);
  });
});

describe("a date that is part of the work: GAIA starts now and keeps the words", () => {
  it.each([
    "Find three good Italian restaurants near the office for Friday lunch",
    "Book a table for 2 on Saturday at 8pm",
    "Prepare the Q3 deck for Tuesday's board meeting",
    "Send Sam the report by Friday",
    "Summarize the notes from Monday",
  ])("%s", (sentence) => {
    expect(read(sentence)).toEqual(["gaia", "anytime", sentence]);
  });
});

describe("thinking and words are GAIA's work too", () => {
  it.each([
    "Think of three names for the new plan",
    "Come up with a slogan",
    "Tell me how last week went",
    "Work out how much we spent on ads",
  ])("%s", (sentence) => {
    expect(read(sentence)).toEqual(["gaia", "anytime", sentence]);
  });
});

describe("your own to-do", () => {
  it.each([
    ["Remind me to buy milk tomorrow at 6pm", "2026-12-26 18:00", "Buy milk"],
    [
      "Remind me on Monday to renew my passport",
      "2026-12-28",
      "Renew my passport",
    ],
    ["Finish the slides by Friday", "2027-01-01", "Finish the slides"],
    [
      "Buy a present for Saturday's party",
      "2026-12-26",
      "Buy a present for Saturday's party",
    ],
    ["Call the dentist", "anytime", "Call the dentist"],
    ["Think about Lena's offer", "anytime", "Think about Lena's offer"],
    ["Work out", "anytime", "Work out"],
    ["Meeting notes from Monday", "anytime", "Meeting notes from Monday"],
    ["Finish the 1st draft", "anytime", "Finish the 1st draft"],
  ])("%s", (sentence, ...expected) => {
    expect(read(sentence)).toEqual(["you", ...expected]);
  });

  it("keeps the date when you take over a job GAIA would start now", () => {
    const { when } = readSentence("Book a table for 2 on Saturday at 8pm", {
      assignee: "you",
      now: NOW,
    });
    expect(whenOf(when)).toBe("2026-12-26 20:00");
  });
});
