import type { TaskRunResponse } from "@shared/api/generated";

import type { Round, StateCell } from "@/features/tasks/dev/flows/flow.types";
import {
  action,
  asks,
  draft,
  email,
  mail,
  option,
  plain,
  wrote,
  youAsked,
} from "@/features/tasks/dev/flows/make";

/** What can happen to anything GAIA asks, from left to right. */
export const STATES = [
  { id: "new", title: "It comes up" },
  { id: "changing", title: "You change it" },
  { id: "rewriting", title: "GAIA changes it" },
  { id: "answered", title: "You answered" },
  { id: "working", title: "GAIA works" },
  { id: "worked", title: "It worked" },
  { id: "failed", title: "It went wrong" },
  { id: "elsewhere", title: "Answered elsewhere" },
  { id: "ignored", title: "Nobody answered" },
];

/** Everything GAIA can stop at, from top to bottom. */
export const KINDS = [
  { id: "choice", title: "Pick one" },
  { id: "words", title: "Answer in words" },
  { id: "yesno", title: "Yes or no" },
  { id: "draft", title: "One email" },
  { id: "many", title: "Many emails" },
  { id: "mixed", title: "Several things at once" },
  { id: "money", title: "Something that costs money" },
  { id: "fix", title: "Something is broken" },
  { id: "read", title: "Something to read" },
  { id: "task", title: "A task by itself" },
];

const run = (fields: Partial<TaskRunResponse>): TaskRunResponse => ({
  id: `run-${fields.started_at ?? "now"}`,
  calls: [],
  cause: "schedule",
  completed_at: new Date().toISOString(),
  conversation_id: null,
  duration_seconds: 40,
  end_reason: null,
  error_message: null,
  started_at: new Date(Date.now() - 600_000).toISOString(),
  status: "success",
  summary: null,
  ...fields,
});
const FAILED = run({
  status: "failed",
  end_reason: "agent_error",
  error_message: "Google Sheets didn't answer, so no rows were read.",
});

const FLIGHTS = asks("Book the flight to Lisbon", {
  kind: "question",
  happened: "Three flights get you there before noon.",
  prompt: "Which flight?",
  choices: ["AF 1680", "TP 0439", "LH 1172"],
  options: [
    option("AF 1680", { Leaves: "7:20", Price: "$164", Bags: "1 cabin bag" }),
    option("TP 0439", { Leaves: "8:45", Price: "$139", Bags: "None" }),
    option("LH 1172", { Leaves: "6:10", Price: "$121", Bags: "1 checked" }),
  ],
  because: "TP 0439 is $25 cheaper, but you would pay $40 for your bag.",
  story: [
    youAsked("Book me the cheapest sensible flight to Lisbon on Friday."),
  ],
});
const TIMES = asks("Interview at Northwind", {
  kind: "question",
  happened: "Northwind wants to interview you.",
  prompt: "Which time?",
  choices: ["Monday 14:00", "Friday 10:00"],
  story: [
    wrote(
      "Priya Shah",
      "Friday at 10 or Monday at 2?",
      "Would Friday at 10:00 or Monday at 14:00 work for you?",
    ),
  ],
});
const TAXES = asks("File the taxes", {
  kind: "question",
  prompt: "What's the account number the refund should go to?",
  story: [youAsked("File the quarterly taxes when everything is in.")],
});
const MISSED = asks("Book the flight to Lisbon", {
  ...FLIGHTS.ask,
  kind: "question",
  prompt: "Which flight?",
  group: "missed",
  is_missed: true,
});
const ASKED_BACK = asks("File the taxes", {
  ...TAXES.ask,
  kind: "question",
  prompt: "What's the account number the refund should go to?",
  asked_back: "Why do you need that?",
  story: [
    youAsked("File the quarterly taxes when everything is in."),
    {
      ...youAsked("Why do you need that?", 0),
      did: "asked “Why do you need that?”",
      text: null,
      is_talk: true,
    },
  ],
});
const DAY_OFF = asks("Jo's day off", {
  kind: "question",
  happened: "Jo wants Friday off.",
  prompt: "Say yes?",
  choices: ["Yes", "No"],
  because: "Nobody else is away on Friday, and Jo has 6 days left this year.",
  mail: mail(
    "Jo Lindqvist",
    "Could I take Friday off?",
    "Could I take Friday off? Bea covers the desk.",
    "slack",
  ),
});
const REMINDER = asks("Get invoice 214 paid", {
  kind: "draft",
  group: "follow_up",
  happened: "Bright Films hasn't paid invoice 214.",
  prompt: "Remind them?",
  app: "gmail",
  draft: draft(
    "Tom Reyes",
    "tom@brightfilms.example",
    "Re: Invoice 214",
    "Hi Tom,\n\ninvoice 214 was due on December 1. Could you tell me when it goes out?\n\nThanks, Mira",
  ),
  story: [youAsked("Chase Bright Films for invoice 214 until they pay.")],
});
const NOT_SENT = {
  ...REMINDER,
  ask: REMINDER.ask && {
    ...REMINDER.ask,
    problem: "Gmail refused it: tom@brightfilms.example doesn't exist.",
  },
};
const LETTERS = ["Rohan", "Ana", "Mei", "Jonas", "Priya"].map((name) =>
  email(
    `${name.toLowerCase()}@fund.example`,
    "Seed round",
    `Hi ${name},\n\nwe're raising a $1.5M seed round and I thought of you. Would 20 minutes next week work?\n\nLena`,
  ),
);
const ROUND = asks("Seed round outreach", {
  kind: "approval",
  happened: "5 emails are ready to send.",
  prompt: "Check them?",
  app: "gmail",
  actions: LETTERS,
  story: [youAsked("Email the investors in this sheet about our seed round.")],
});
const ROUND_DONE = plain("Seed round outreach", {
  state: "done",
  completed_at: new Date().toISOString(),
});
const MINA = asks("Start Mina on Monday", {
  kind: "approval",
  happened: "GAIA wants to do 3 things.",
  prompt: "Check them?",
  actions: [
    email(
      "mina@keller.example",
      "Your first day",
      "Hi Mina,\n\nwe start at 9:30 on Monday.\n\nLena",
    ),
    action(
      "slack",
      "Send a Slack message to #team",
      { Channel: "team" },
      "Mina joins us on Monday. Say hi!",
    ),
    action("googlecalendar", "Add “Mina's first week” to your calendar", {
      When: "Monday to Friday",
    }),
  ],
  story: [youAsked("Mina starts on Monday. Set up everything.")],
});
const PRESENT = asks("A present for Nina", {
  kind: "approval",
  prompt: "Buy the marble run for $23.40?",
  actions: [
    action("browser", "Buy the marble run", {
      Price: "$19 + $4.40 delivery",
      Arrives: "Thursday",
      "Paid with": "Card ending 4410",
    }),
  ],
  story: [youAsked("Something for Nina's party, not more than twenty bucks.")],
});
const BLIND = asks("Internships at Lumen", {
  kind: "blind",
  happened: "GAIA can't see Lumen's jobs right now.",
  prompt: "Look somewhere else?",
  because: "The page asks for a sign-in. GAIA keeps trying.",
});
const SIGNED_OUT = asks("Thursday's LinkedIn post", {
  kind: "reconnect",
  happened: "GAIA was signed out of LinkedIn.",
  prompt: "Sign in to LinkedIn again?",
  connects: "linkedin",
  app: "linkedin",
});
const REPORT = asks("Compare rivals on price", {
  kind: "read",
  happened: "I compared 10 rivals on price.",
  prompt: "Take a look?",
  result:
    "You're the third cheapest.\n\n| | A month | Seats |\n|---|---|---|\n| Larkbase | $15 | 1 |\n| You | $19 | No limit |\n| Quillo | $24 | 5 |",
  story: [youAsked("How do our prices compare with the 10 closest rivals?")],
});
const REPEAT = {
  state: "standing",
  is_repeating: true,
  run_count: 6,
} as const;
const latest = (last: TaskRunResponse, isUnseen = false) => ({
  latest_run: {
    id: last.id,
    started_at: last.started_at,
    status: last.status,
    summary: last.summary,
    error_message: last.error_message,
    is_unseen_failure: isUnseen,
  },
});

/** Each kind in each state worth looking at, judged against the code on December 27. */
export const CELLS: StateCell[] = [
  // Pick one
  {
    kind: "choice",
    state: "new",
    verdict: "good",
    shows: { on: "phone", task: FLIGHTS },
  },
  {
    kind: "choice",
    state: "changing",
    verdict: "missing",
    round: "later",
    problem:
      "When the answer is a time, you can only type it. Nothing shows when you are free.",
    fix: "Tap a free slot from your calendar, next to the times they offered.",
    shows: { on: "phone", task: TIMES },
  },
  {
    kind: "choice",
    state: "answered",
    verdict: "good",
    shows: { on: "page", task: DAY_OFF, undo: "GAIA is on it" },
  },
  {
    kind: "choice",
    state: "elsewhere",
    verdict: "weak",
    round: "next",
    problem:
      "You answer in Telegram while this page is open. It turns into another page without a word.",
    fix: "The card stays and says “You picked AF 1680 in Telegram”, then moves on.",
    shows: {
      on: "page",
      task: plain("Book the flight to Lisbon", { state: "running" }),
    },
  },
  {
    kind: "choice",
    state: "ignored",
    verdict: "good",
    shows: { on: "phone", task: MISSED },
  },

  // Answer in words
  {
    kind: "words",
    state: "new",
    verdict: "good",
    shows: { on: "phone", task: TAXES },
  },
  {
    kind: "words",
    state: "changing",
    verdict: "weak",
    round: "later",
    problem:
      "An account number is typed like a chat message: letters on the keyboard, no check, and it stays readable.",
    fix: "A number field that checks it while you type and shows only the last 4 digits after.",
    shows: { on: "phone", task: TAXES },
  },
  {
    kind: "words",
    state: "answered",
    verdict: "good",
    shows: { on: "page", task: TAXES, undo: "GAIA is on it" },
  },
  {
    kind: "words",
    state: "working",
    verdict: "good",
    shows: { on: "phone", task: ASKED_BACK },
  },

  // Yes or no
  {
    kind: "yesno",
    state: "new",
    verdict: "good",
    shows: { on: "phone", task: DAY_OFF },
  },
  {
    kind: "yesno",
    state: "changing",
    verdict: "weak",
    round: "next",
    problem: "Later always means tomorrow morning.",
    fix: "Hold or tap the arrow: tonight, tomorrow, Monday, or pick a time.",
    shows: { on: "phone", task: DAY_OFF },
  },

  // One email
  {
    kind: "draft",
    state: "new",
    verdict: "good",
    shows: { on: "phone", task: REMINDER },
  },
  {
    kind: "draft",
    state: "changing",
    verdict: "good",
    shows: {
      on: "page",
      task: REMINDER,
      edits: {
        words:
          "Hi Tom,\n\ninvoice 214 was due on December 1. Please pay it by Friday.\n\nThanks, Mira",
      },
    },
  },
  {
    kind: "draft",
    state: "rewriting",
    verdict: "good",
    shows: { on: "phone", task: REMINDER, edits: { underWay: 1 } },
  },
  {
    kind: "draft",
    state: "answered",
    verdict: "missing",
    round: "next",
    problem:
      "Files can't be shown. If the email has an attachment, you don't see it before you say yes.",
    fix: "Each file as a small card under the text: name, first page, and a cross to leave it out.",
    shows: { on: "phone", task: REMINDER },
  },
  {
    kind: "draft",
    state: "failed",
    verdict: "good",
    shows: { on: "phone", task: NOT_SENT },
  },

  // Many emails
  {
    kind: "many",
    state: "new",
    verdict: "good",
    shows: { on: "page", task: ROUND },
  },
  {
    kind: "many",
    state: "rewriting",
    verdict: "good",
    shows: {
      on: "phone",
      task: ROUND,
      edits: {
        underWay: 3,
        shared: { said: "say $2M", progress: { done: 2, of: 5 } },
      },
    },
  },
  {
    kind: "many",
    state: "failed",
    verdict: "missing",
    round: "first",
    problem: "If 4 go out and 1 bounces, nothing on the page says which one.",
    fix: "The same list with a tick or a cross on each, and “Try Jonas again”.",
    shows: {
      on: "page",
      task: ROUND_DONE,
      runs: [run({ summary: "Sent the emails" })],
    },
  },

  // Several things at once
  {
    kind: "mixed",
    state: "new",
    verdict: "good",
    shows: { on: "phone", task: MINA },
  },
  {
    kind: "mixed",
    state: "worked",
    verdict: "missing",
    round: "later",
    problem:
      "After the 8 seconds nothing can be taken back, though a calendar entry easily could.",
    fix: "“Take it back” next to each thing that can still be undone.",
    shows: {
      on: "page",
      task: plain("Start Mina on Monday", { state: "done" }),
      runs: [run({ summary: "Wrote to Mina, told #team and added the week" })],
    },
  },

  // Money
  {
    kind: "money",
    state: "new",
    verdict: "weak",
    round: "next",
    problem:
      "Spending $23 looks the same as any yes. “Yes” doesn't say the amount.",
    fix: "The button says “Pay $23.40”, and over the limit you set it says so in orange.",
    shows: { on: "phone", task: PRESENT },
  },

  // Broken
  {
    kind: "fix",
    state: "new",
    verdict: "good",
    shows: { on: "phone", task: SIGNED_OUT },
  },
  {
    kind: "fix",
    state: "changing",
    verdict: "weak",
    round: "first",
    problem:
      "“Fix it” leaves the card and opens the app, like the taxes card did.",
    fix: "Type where to look instead, right here.",
    shows: { on: "phone", task: BLIND },
  },

  // Read
  {
    kind: "read",
    state: "new",
    verdict: "good",
    shows: { on: "page", task: REPORT },
  },
  {
    kind: "read",
    state: "answered",
    verdict: "weak",
    round: "next",
    problem: "On the phone you can't ask about a result. Only “Got it”.",
    fix: "“Ask GAIA about this” under it, as on the page.",
    shows: { on: "phone", task: REPORT },
  },

  // A task by itself
  {
    kind: "task",
    state: "new",
    verdict: "weak",
    round: "later",
    problem: "The first day is an empty page that says “Hand it anything”.",
    fix: "Three things to tap that fit the apps you connected.",
  },
  {
    kind: "task",
    state: "working",
    verdict: "weak",
    round: "next",
    problem: "It only says “is working on it”, for ten seconds or ten minutes.",
    fix: "One live line: “Reading 40 rows in your sheet”, and Stop.",
    shows: {
      on: "page",
      task: plain("Find a new accountant", { state: "running" }),
    },
  },
  {
    kind: "task",
    state: "worked",
    verdict: "good",
    shows: {
      on: "page",
      task: plain("Monday numbers", { ...REPEAT, ...latest(run({})) }),
      runs: [
        run({
          summary:
            "41 new studios, 6 left, $18,420 earned\n\nMost came from the podcast.",
        }),
      ],
    },
  },
  {
    kind: "task",
    state: "failed",
    verdict: "missing",
    round: "first",
    problem:
      "It failed this morning, and the list looks as if nothing happened.",
    fix: "“Didn't work” in red on its row, with why and “Try again” when you open it.",
    shows: {
      on: "row",
      task: plain("Monday numbers", { ...REPEAT, ...latest(FAILED, true) }),
    },
  },
  {
    kind: "task",
    state: "ignored",
    verdict: "weak",
    round: "later",
    problem:
      "When your AI usage runs out you get one message, but Tasks looks as if everything still runs.",
    fix: "One line on top of Tasks: what is on hold, until when, and how to go on.",
    shows: {
      on: "page",
      task: plain("Monday numbers", {
        ...REPEAT,
        ...latest(run({ status: "skipped" })),
      }),
      runs: [
        run({
          status: "skipped",
          end_reason: "cost_budget",
          summary: "Skipped: you are out of AI usage for now",
        }),
      ],
    },
  },
];

/** When I would do each of them. */
export const ROUNDS: { id: Round; title: string }[] = [
  { id: "first", title: "I'd fix these first" },
  { id: "next", title: "Then these" },
  { id: "later", title: "These can wait" },
];

/** The ones to decide about, numbered in the order I would do them. */
export const DECISIONS = ROUNDS.flatMap(({ id }) =>
  CELLS.filter(({ round }) => round === id),
).map((cell, at) => ({ ...cell, number: at + 1 }));
export const idOf = ({ kind, state }: Pick<StateCell, "kind" | "state">) =>
  `${kind}/${state}`;

/** What the choice about one of them is kept under. */
export const decisionOf = (id: string) => `decide/${id}`;
