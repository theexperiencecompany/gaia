import type { ApprovalRequestData } from "@gaia/shared/chat/approvals";
import { type MascotActivity, stateForTool } from "@gaia/shared/mascot/state";
import type { ChatListRow } from "../components/chat/chat-rows";
import type { WorkingLine } from "../gaia/WorkingRow";
import {
  answered,
  approval,
  asked,
  type MadeUpStep,
  timelineOf,
} from "./made-up-rows";

/** One moment of a made-up chat. */
export interface ChatMoment {
  rows: readonly ChatListRow[];
  activity: MascotActivity;
  working?: WorkingLine;
  asks?: readonly ApprovalRequestData[];
  /** How long before the next; absent stays. */
  ms?: number;
}

const HISTORY = [
  [
    "What's on today?",
    "Three meetings. Standup at 10, a call with Priya at 1, and the board at 4.",
  ],
  [
    "Move the board to tomorrow",
    "Done. It's tomorrow at 4 now, and I told everyone why.",
  ],
  [
    "Draft a note to Priya about the launch",
    "Here's a start:\n\nHi Priya, the launch is on track for Friday. Two things need you before then: the pricing page, and a yes on the email.\n\nWant me to send it?",
  ],
  ["Yes, send it", "Sent. I'll tell you when Priya answers."],
  [
    "Anything I'm forgetting?",
    "Your passport runs out in March, and the renewal takes about six weeks. I can fill in the form tonight if you like.",
  ],
].flatMap(([question = "", answer = ""], index) => [
  asked(`${index}`, question),
  answered(`${index}`, [answer]),
]);

const IDLE: MascotActivity = { state: "idle" };
const line = (
  text: string,
  detail: string | null = null,
  note: string | null = null,
): WorkingLine => ({ text, detail, note });

const DENTIST: readonly MadeUpStep[] = [
  {
    tool: "web_search_tool",
    category: "search",
    message: "Searching the web",
  },
  {
    tool: "GOOGLE_MAPS_TEXT_SEARCH",
    category: "google_maps",
    message: "Checking what is near you",
    app: "Google Maps",
  },
  {
    tool: "GOOGLECALENDAR_EVENTS_LIST",
    category: "googlecalendar",
    message: "Reading your calendar",
    app: "Google Calendar",
  },
];
const REPLY: readonly MadeUpStep[] = [
  {
    tool: "GMAIL_FETCH_MESSAGE",
    category: "gmail",
    message: "Reading the thread",
    app: "Gmail",
  },
  {
    tool: "GMAIL_CREATE_EMAIL_DRAFT",
    category: "gmail",
    message: "Writing the reply",
    app: "Gmail",
  },
];
const NOTE = "This one takes a bit. You can close the app, I'll buzz you.";

const actOf = ({ tool, category }: MadeUpStep): MascotActivity => ({
  state: stateForTool({ tool_name: tool, tool_category: category }),
  date: { day: 26, month: "DEC" },
});

const thinking = (rows: readonly ChatListRow[]): ChatMoment => ({
  rows,
  activity: { state: "thinking" },
  working: line("Thinking"),
  ms: 1400,
});

/** Each step in turn: under way beside GAIA, then an icon in the row above. */
const stepping = (
  id: string,
  rows: readonly ChatListRow[],
  steps: readonly MadeUpStep[],
): ChatMoment[] =>
  steps.map((step, index) => ({
    rows: [
      ...rows,
      answered(id, [], {
        streaming: true,
        timeline: timelineOf(steps.slice(0, index + 1), true),
      }),
    ],
    activity: actOf(step),
    working: line(step.message, step.app ?? null, index === 2 ? NOTE : null),
    ms: 2000,
  }));

/** The answer arriving a few words at a time, then whole. */
function writing(
  id: string,
  rows: readonly ChatListRow[],
  steps: readonly MadeUpStep[],
  bubbles: readonly string[],
): ChatMoment[] {
  const timeline = timelineOf(steps, false);
  const words = (bubbles[0] ?? "").split(" ");
  const parts = Array.from({ length: Math.ceil(words.length / 3) }, (_, part) =>
    words.slice(0, (part + 1) * 3).join(" "),
  );
  return [
    ...parts.map((text) => ({
      rows: [...rows, answered(id, [text], { streaming: true, timeline })],
      activity: { state: "writing" } as const,
      ms: 130,
    })),
    {
      rows: [...rows, answered(id, bubbles, { timeline })],
      activity: { state: "done" },
      ms: 2600,
    },
  ];
}

const rest = (rows: readonly ChatListRow[]): ChatMoment => ({
  rows,
  activity: IDLE,
});

/** A whole turn for whatever was sent. */
export function turnFor(
  text: string,
  before: readonly ChatListRow[],
  id: string,
): ChatMoment[] {
  const rows = [...before, asked(id, text)];
  const ended = writing(id, rows, DENTIST, [
    "Smile Studio is open Saturday 9 to 2, ten minutes away. You are free all morning. Want me to book the 10 am?",
  ]);
  return [
    thinking(rows),
    ...stepping(id, rows, DENTIST),
    ...ended,
    rest(ended.at(-1)?.rows ?? rows),
  ];
}

const TO_SAM = approval("sam", {
  action: "Send an email",
  headline: "Send an email to Sam",
  details: [
    { label: "Subject", value: "Re: Contract" },
    {
      label: "Message",
      value:
        "Hi Sam, yes, happy with the contract as it is. I will sign it today.",
      expandable: true,
    },
  ],
});
const MORE_ASKS = [
  TO_SAM,
  approval(
    "invite",
    {
      action: "Create an event",
      headline: "Invite Sam to the signing on Friday",
    },
    { integration_name: "Google Calendar" },
  ),
  approval(
    "slack",
    { action: "Post a message", headline: "Tell the team in #legal" },
    { integration_name: "Slack" },
  ),
];
const TWO_DAYS_MS = 2 * 24 * 60 * 60 * 1000;

const SAM = [...HISTORY.slice(0, 4), asked("sam", "Reply to Sam")];

/** GAIA waits for an answer to each of these in turn. */
export const asking = (asks: readonly ApprovalRequestData[]): ChatMoment => ({
  rows: [
    ...SAM,
    answered("sam", ["Here is what I will send."], {
      timeline: timelineOf(REPLY, false, asks),
    }),
  ],
  activity: asks.length > 0 ? { state: "needsYou" } : { state: "sending" },
  asks,
  ms: asks.length > 0 ? undefined : 1600,
});

export const afterAsking = (isYes: boolean): ChatMoment[] => {
  const rows = [
    ...SAM,
    answered("sam", [isYes ? "Sent." : "Okay, I left it as a draft."], {
      timeline: timelineOf(REPLY, false),
    }),
  ];
  return [
    { rows, activity: { state: isYes ? "done" : "idle" }, ms: 2600 },
    rest(rows),
  ];
};

const FIRST_CHAT = answered(
  "first",
  [
    "You're in.",
    "Every morning I can send you a brief of your day, and sort your inbox while you sleep.",
    "You're a founder. What's first?",
  ],
  {
    followUps: [
      "Reply to the emails waiting on me",
      "Prep me for tomorrow's meetings",
      "Find out what my competitors shipped",
      "Remind me to pay the rent on the 1st",
      "Something else",
    ],
  },
);

const DENTIST_ROWS = [
  ...HISTORY.slice(0, 4),
  asked("dentist", "Find me a dentist for Saturday"),
];
const staying = (moment: ChatMoment | undefined): ChatMoment[] =>
  moment ? [{ ...moment, ms: undefined }] : [];

/** Every state of the chat, by the name that opens it: /dev/chat?state= */
export const CHAT_STATES = {
  idle: () => [rest(HISTORY)],
  first: () => [rest([FIRST_CHAT])],
  turn: () =>
    turnFor("Find me a dentist for Saturday", HISTORY.slice(0, 4), "dentist"),
  thinking: () => staying(thinking(DENTIST_ROWS)),
  working: () => staying(stepping("dentist", DENTIST_ROWS, DENTIST).at(1)),
  slow: () => staying(stepping("dentist", DENTIST_ROWS, DENTIST).at(2)),
  writing: () =>
    writing("dentist", DENTIST_ROWS, DENTIST, [
      "Smile Studio is open Saturday 9 to 2, ten minutes away. You are free all morning, so any time works. They take new patients, and the first visit is an hour. Want me to book the 10 am?",
    ]),
  failed: () => [
    {
      rows: [
        ...DENTIST_ROWS,
        answered("dentist", [], {
          failureLine: "Something went wrong on my side.",
          canRetry: true,
        }),
      ],
      activity: { state: "stuck" },
    },
  ],
  ask: () => [asking([TO_SAM])],
  asks: () => [asking(MORE_ASKS)],
  old: () => [
    asking([
      {
        ...TO_SAM,
        asked_at: new Date(Date.now() - TWO_DAYS_MS).toISOString(),
      },
    ]),
  ],
} satisfies Record<string, () => ChatMoment[]>;

/** An empty chat, opened on one of the made-up days below. */
export const NOTHING_YET = (): ChatMoment[] => [rest([])];

export type ChatStateName = keyof typeof CHAT_STATES;
export const isChatState = (name: string | undefined): name is ChatStateName =>
  name !== undefined && name in CHAT_STATES;
