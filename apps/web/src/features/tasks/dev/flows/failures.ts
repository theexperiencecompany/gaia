import type {
  AskSentMail,
  TaskFailure,
  TaskResponse,
  TaskRunResponse,
} from "@shared/api/generated";

import type { Shown } from "@/features/tasks/dev/flows/flow.types";
import { asks, email, plain, youAsked } from "@/features/tasks/dev/flows/make";

const MINUTE_MS = 60_000;
const at = (minutes: number) =>
  new Date(Date.now() + minutes * MINUTE_MS).toISOString();

// ---- a task that did not work ----

const WHY = "Google Sheets didn't answer.";
const FAILURE: TaskFailure = {
  run_id: "run-failed",
  at: at(-8),
  why: WHY,
  after: "tries_again",
  after_at: at(52),
  may_be_half_done: false,
  is_unseen: true,
};
const RUNS: TaskRunResponse[] = [
  {
    id: FAILURE.run_id,
    calls: [
      { app: "googlesheets", label: "Reading the sheet", failed: true },
      { app: "googlesheets", label: "Reading the sheet again", failed: true },
    ],
    cause: "schedule",
    completed_at: at(-8),
    conversation_id: null,
    duration_seconds: 60,
    end_reason: "agent_error",
    started_at: at(-9),
    status: "failed",
    summary: WHY,
  },
  {
    id: "run-worked",
    calls: [],
    cause: "schedule",
    completed_at: at(-7 * 24 * 60),
    conversation_id: null,
    duration_seconds: 60,
    end_reason: null,
    started_at: at(-7 * 24 * 60),
    status: "success",
    summary: "41 new studios, 6 left, $18,420 earned",
  },
];

const failed = (
  title: string,
  failure: Partial<TaskFailure> = {},
): TaskResponse =>
  plain(title, {
    state: "standing",
    is_repeating: true,
    run_count: 6,
    latest_run: {
      id: FAILURE.run_id,
      started_at: at(-9),
      status: "failed",
      summary: failure.why === null ? null : WHY,
    },
    failure: { ...FAILURE, ...failure },
  });
export const MONDAY_NUMBERS = failed("Monday numbers");

// ---- mails that reached nobody ----

const OLD = "jonas@erstmarkt.example";
const NEW = "jonas@erstmarkt.de";
const LETTER =
  "Hi Jonas,\n\nwe're raising a $1.5M seed round and I thought of you. Would 20 minutes next week work?\n\nLena";
const AGAIN = email(NEW, "Seed round", LETTER);

const sent = (name: string, minutes: number): AskSentMail => ({
  id: `sent-${name}`,
  name,
  to: `${name.toLowerCase()}@fund.example`,
  sent_at: at(minutes),
  trouble: null,
  fate: "went_out",
  again_id: null,
});
const lost = (name: string, mail: Partial<AskSentMail> = {}): AskSentMail => ({
  ...sent(name, -30),
  to: OLD,
  trouble: `${OLD} doesn't exist`,
  fate: "returned",
  ...mail,
});
const OTHERS = [
  sent("Rohan", -31),
  sent("Ana", -31),
  sent("Mei", -30),
  sent("Priya", -30),
];
const STORY = [
  youAsked("Email the investors in this sheet about our seed round."),
];

export const RETURNED = asks("Seed round outreach", {
  kind: "approval",
  happened: "4 went out. Jonas's came back.",
  because: "The address doesn't exist. I found another address.",
  prompt: `Send it to ${NEW}?`,
  app: "gmail",
  actions: [AGAIN],
  mails: [lost("Jonas", { again_id: AGAIN.id }), ...OTHERS],
  story: STORY,
});
const NO_ADDRESS = asks("Seed round outreach", {
  kind: "undelivered",
  happened: "4 went out. Jonas's came back.",
  because: "The address doesn't exist.",
  prompt: "What's Jonas's right address?",
  app: "gmail",
  mails: [lost("Jonas"), ...OTHERS],
  story: STORY,
});
const FULL_INBOX = asks("Seed round outreach", {
  kind: "undelivered",
  happened: "4 went out. Jonas's came back.",
  because: "Their inbox is full.",
  prompt: "Send it again?",
  choices: ["Send again"],
  app: "gmail",
  mails: [lost("Jonas", { trouble: `The inbox of ${OLD} is full` }), ...OTHERS],
  story: STORY,
});
const TWO_LOST = asks("Seed round outreach", {
  kind: "undelivered",
  happened: "3 went out. 2 didn't go out.",
  prompt: "Where should they go instead?",
  app: "gmail",
  mails: [
    lost("Jonas", { fate: "refused", sent_at: null }),
    lost("Mei", {
      to: "mei@nordlicht.example",
      trouble: "mei@nordlicht.example doesn't exist",
      fate: "refused",
      sent_at: null,
    }),
    ...OTHERS.filter(({ name }) => name !== "Mei"),
  ],
  story: STORY,
});

/** Everything that can go wrong with a task, each on a page of its own under /dev/flows/failures. */
export const FAILURES: Record<string, Shown> = {
  row: { on: "row", task: MONDAY_NUMBERS },
  "row-no-reason": {
    on: "row",
    task: failed("Monday numbers", { why: null, after: "stopped" }),
  },
  page: {
    on: "page",
    task: failed("Monday numbers", { is_unseen: false }),
    runs: RUNS,
  },
  "page-next-time": {
    on: "page",
    task: failed("Monday numbers", {
      after: "comes_round",
      after_at: at(7 * 24 * 60),
      is_unseen: false,
    }),
    runs: RUNS,
  },
  "page-stopped": {
    on: "page",
    task: failed("Monday numbers", {
      why: null,
      after: "stopped",
      after_at: null,
      may_be_half_done: true,
    }),
  },
  "mails-page": { on: "page", task: RETURNED },
  "mails-phone": { on: "phone", task: RETURNED },
  "mails-row": { on: "row", task: RETURNED },
  "no-address-page": { on: "page", task: NO_ADDRESS },
  "no-address-phone": { on: "phone", task: NO_ADDRESS },
  "full-inbox-page": { on: "page", task: FULL_INBOX },
  "full-inbox-phone": { on: "phone", task: FULL_INBOX },
  "two-lost-page": { on: "page", task: TWO_LOST },
};
