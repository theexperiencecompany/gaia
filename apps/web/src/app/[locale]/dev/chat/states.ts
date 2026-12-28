import type { TemporaryChat } from "@shared/api/generated";
import {
  type ConversationView,
  DISPLAY_STATE,
  EMPTY_CONVERSATION_VIEW,
  REPLY_OUTCOME,
  type ScreenItem,
} from "@shared/conversation";
import { replyItem, userItem } from "@shared/conversation/testing";
import { type Moment, type Opening, openingFor } from "@shared/mascot/moments";
import { type MadeUpTool, TOOLS, timelineOf } from "./tools";

/** One moment of a made-up chat: a conversation as the server has it, or a new one. */
export interface ChatMoment {
  view?: ConversationView;
  opening?: Opening;
  /** The conversation is a temporary chat of this kind. */
  temporary?: TemporaryChat;
  /** What is in the message box. */
  draft?: string;
  /** How long before the next; absent stays. */
  ms?: number;
}

export interface ChatState {
  id: string;
  name: string;
  group: "Reply" | "Layout" | "Tools" | "New chat" | "Temporary";
  moments: () => ChatMoment[];
}

/** Everything was said just now, so it is one day. */
const today = <Item extends ScreenItem>(item: Item): Item => ({
  ...item,
  at: new Date().toISOString(),
});

const HISTORY: ScreenItem[] = [
  userItem("u1", 1, "What's on today?"),
  replyItem(
    "r1",
    2,
    "Three meetings. Standup at 10, a call with Priya at 1, and the board at 4.",
    REPLY_OUTCOME.ANSWERED,
  ),
  userItem("u2", 3, "Move the board to tomorrow"),
  replyItem(
    "r2",
    4,
    ["Done.", "It's tomorrow at 4 now, and I told everyone why."],
    REPLY_OUTCOME.ANSWERED,
  ),
].map(today);
const ASKED = [
  ...HISTORY,
  today(userItem("u3", 5, "Find me a dentist for Saturday")),
];
const ANSWER =
  "Smile Studio is open Saturday 9 to 2, ten minutes away. You are free all morning, so any time works. They take new patients, and the first visit is an hour. Want me to book the 10 am?";
const HEAD = 6;

type Display = ConversationView["display"];

const viewOf = (
  items: readonly ScreenItem[],
  display: Display = DISPLAY_STATE.IDLE,
  more: Partial<ConversationView> = {},
): ConversationView => ({
  ...EMPTY_CONVERSATION_VIEW,
  items,
  display,
  head: HEAD,
  screenHead: HEAD,
  ...more,
});

/** GAIA's reply while it is still being made. */
const making = (
  tools: readonly MadeUpTool[],
  isRunning: boolean,
  text = "",
): ConversationView =>
  viewOf(ASKED, isRunning ? DISPLAY_STATE.WORKING : DISPLAY_STATE.THINKING, {
    drafts: [
      {
        attemptId: "a1",
        replyId: "r3",
        nextIndex: 0,
        content: {
          bubbles: text ? [text] : [],
          timeline: timelineOf(tools, isRunning),
          follow_up_actions: [],
        },
      },
    ],
  });

const ended = (
  more: Partial<ReturnType<typeof replyItem>>,
  text = "",
): ConversationView =>
  viewOf([
    ...ASKED,
    { ...today(replyItem("r3", HEAD, text, REPLY_OUTCOME.ANSWERED)), ...more },
  ]);

const thinking = (ms?: number): ChatMoment => ({
  view: viewOf(ASKED, DISPLAY_STATE.THINKING),
  ms,
});

const toolNamed = (name: string): MadeUpTool => {
  const tool = TOOLS.find((one) => one.name === name);
  if (!tool) throw new Error(`No made-up tool is called ${name}`);
  return tool;
};
/** Without the card a calendar puts up, which would be all there is to see. */
const DENTIST: readonly MadeUpTool[] = [
  ...["Search the web", "Maps", "Slack"].map(toolNamed),
  { ...toolNamed("Calendar"), cards: {} },
];

const using = (tools: readonly MadeUpTool[], ms: number): ChatMoment[] =>
  tools.map((_, index) => ({
    view: making(tools.slice(0, index + 1), true),
    ms,
  }));

/** The answer arriving a few words at a time. */
function writing(tools: readonly MadeUpTool[]): ChatMoment[] {
  const words = ANSWER.split(" ");
  return Array.from({ length: Math.ceil(words.length / 2) }, (_, part) => ({
    view: making(tools, false, words.slice(0, (part + 1) * 2).join(" ")),
    ms: 130,
  }));
}

const done = (tools: readonly MadeUpTool[]): ChatMoment => ({
  view: ended({ timeline: timelineOf(tools, false) }, ANSWER),
});

const REPLIES: readonly ChatState[] = [
  {
    id: "turn",
    name: "A whole turn",
    group: "Reply",
    moments: () => [
      { view: viewOf(HISTORY), ms: 1200 },
      thinking(2200),
      ...using(DENTIST, 2400),
      ...writing(DENTIST),
      done(DENTIST),
    ],
  },
  {
    id: "idle",
    name: "At rest",
    group: "Reply",
    moments: () => [{ view: viewOf(HISTORY) }],
  },
  {
    id: "thinking",
    name: "Thinking",
    group: "Reply",
    moments: () => [thinking()],
  },
  {
    id: "thoughts",
    name: "Thinking, line after line",
    group: "Reply",
    // Each thinking phase picks a playful line of its own.
    moments: () =>
      Array.from({ length: 12 }, () => [
        thinking(1700),
        { view: viewOf(ASKED, DISPLAY_STATE.WORKING), ms: 60 },
      ])
        .flat()
        .concat(thinking()),
  },
  {
    id: "working",
    name: "Working in the background",
    group: "Reply",
    moments: () => [{ view: viewOf(ASKED, DISPLAY_STATE.WORKING) }],
  },
  {
    id: "asking",
    name: "Waiting for a yes",
    group: "Reply",
    moments: () => [{ view: viewOf(ASKED, DISPLAY_STATE.AWAITING_APPROVAL) }],
  },
  {
    id: "writing",
    name: "Writing the answer",
    group: "Reply",
    moments: () => [thinking(900), ...writing([]), done([])],
  },
  {
    id: "done",
    name: "Done",
    group: "Reply",
    moments: () => [thinking(1300), done([])],
  },
  {
    id: "failed",
    name: "Something went wrong",
    group: "Reply",
    moments: () => [
      thinking(1300),
      {
        view: ended({
          outcome: REPLY_OUTCOME.FAILED,
          failure: "model_error",
          failure_line: "Something went wrong on my side.",
          retry_target: "u3",
        }),
      },
    ],
  },
  {
    id: "stopped",
    name: "Stopped halfway",
    group: "Reply",
    moments: () => [
      ...writing([]).slice(0, 6),
      {
        view: ended(
          { outcome: REPLY_OUTCOME.STOPPED },
          `${ANSWER.slice(0, 74)}`,
        ),
      },
    ],
  },
];

const FIVE = [
  "Search the web",
  "Maps",
  "Read email",
  "Slack",
  "Notion",
  "Calendar",
].map(toolNamed);
const LONG: MadeUpTool = {
  ...toolNamed("Read email"),
  message:
    "Reading the whole thread with Priya, Sam and the venue about Friday's launch dinner, back to the first message",
};
const LONG_ANSWER = [ANSWER, ANSWER, "Want me to book it?"].join("\n\n");

/** What stretches the layout: many tools, long words, long answers. */
const SECRET: ConversationView = {
  ...EMPTY_CONVERSATION_VIEW,
  items: [
    userItem("u1", 1, "What do I get my sister for her 30th?"),
    replyItem(
      "r1",
      2,
      ["Depends on her. What does she do on a free Sunday?"],
      REPLY_OUTCOME.ANSWERED,
    ),
  ].map(today),
};

const LAYOUTS: readonly ChatState[] = [
  {
    id: "layout-one",
    name: "One tool done",
    group: "Layout",
    moments: () => [{ view: making(DENTIST.slice(0, 2), true) }],
  },
  {
    id: "layout-five",
    name: "Five tools done",
    group: "Layout",
    moments: () => [{ view: making([...FIVE.slice(0, 5), LONG], true) }],
  },
  {
    id: "layout-long",
    name: "A long line",
    group: "Layout",
    moments: () => [{ view: making([LONG], true) }],
  },
  {
    id: "layout-answer",
    name: "A long answer after five tools",
    group: "Layout",
    moments: () => [
      {
        view: ended(
          {
            timeline: timelineOf(FIVE.slice(0, 5), false),
            bubbles: LONG_ANSWER.split("\n\n"),
          },
          ANSWER,
        ),
      },
    ],
  },
];

const TOOL_STATES: readonly ChatState[] = TOOLS.map((tool) => ({
  id: `tool-${tool.name.toLowerCase().replace(/\W+/g, "-")}`,
  name: tool.name,
  group: "Tools",
  moments: () => [{ view: making([tool], true) }],
}));

const at = (time: string) => `2026-12-24T${time}:00`;
const opens = (when: string, moment?: Moment): Opening =>
  openingFor(moment, new Date(when), "Ada");
const review: Moment = {
  kind: "event",
  title: "Design review",
  starts_at: at("15:00"),
  ends_at: at("15:45"),
};

const newChat = (
  id: string,
  name: string,
  opening: () => Opening,
): ChatState => ({
  id: `new-${id}`,
  name,
  group: "New chat",
  moments: () => [{ opening: opening() }],
});

const LETTER = "Book a table for four on Friday, somewhere quiet";

const NEW_CHATS: readonly ChatState[] = [
  newChat("morning", "Morning", () => opens(at("08:30"))),
  newChat("day", "Afternoon", () => opens(at("14:00"))),
  newChat("evening", "Evening", () => opens(at("19:00"))),
  newChat("friday", "Friday evening", () => opens("2026-12-25T18:00:00")),
  newChat("night", "Late at night", () => opens(at("23:40"))),
  newChat("soon", "A meeting soon", () => opens(at("14:50"), review)),
  newChat("meeting", "In a meeting", () => opens(at("15:10"), review)),
  newChat("reminder", "A reminder", () =>
    opens(at("17:20"), {
      kind: "reminder",
      title: "Pay the rent",
      due_at: at("18:00"),
    }),
  ),
  newChat("mail", "Mail is waiting", () =>
    opens(at("11:00"), { kind: "mail", count: 3, sender: "Sam" }),
  ),
  newChat("clear", "All clear", () =>
    opens(at("20:00"), { kind: "all_clear" }),
  ),
  {
    id: "new-writing",
    name: "While you write",
    group: "New chat",
    moments: () => {
      const opening = opens(at("23:40"));
      return [
        { opening, draft: "", ms: 1800 },
        ...Array.from(LETTER, (_, index) => ({
          opening,
          draft: LETTER.slice(0, index + 1),
          ms: 90,
        })),
        { opening, draft: LETTER, ms: 3000 },
        { opening, draft: "" },
      ];
    },
  },
];

/** By themselves: the store they are read from is one for the page, so no two chats are shown beside each other. */
const TEMPORARY: readonly ChatState[] = [
  {
    id: "temporary",
    name: "Memories off",
    group: "Temporary",
    moments: () => [{ view: SECRET, temporary: "without_memory" }],
  },
  {
    id: "temporary-memories",
    name: "Memories on",
    group: "Temporary",
    moments: () => [{ view: SECRET, temporary: "with_memory" }],
  },
  {
    id: "new-temporary",
    name: "Starting one",
    group: "Temporary",
    moments: () => [
      { opening: opens(at("14:00")), temporary: "without_memory" },
    ],
  },
];

export const CHAT_STATES: readonly ChatState[] = [
  ...REPLIES,
  ...LAYOUTS,
  ...TOOL_STATES,
  ...NEW_CHATS,
  ...TEMPORARY,
];
