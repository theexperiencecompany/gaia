/**
 * Rule (bots_shared.cursor_never_behind): the delivery cursor a follow records never moves
 * backwards, across a restart too, and never claims a reply that is still owed: a report names
 * a reply as delivered only after every bubble of it reached the chat.
 *
 * Covers libs/shared/ts/src/bots/conversation/follower.ts (ConversationFollower: apply, the
 * reply's bubble sends, recordDelivered and deliveredThrough) on a platform that sends a reply
 * once it settles. Every report the follower makes is kept; a restart takes the last one as the
 * server's cursor and opens on the whole screen again, as followers.ts's reopen does. The
 * pause between two bubbles ends when the model says, and one platform send fails.
 *
 * Needs tla 0.0.22: the pause between bubbles is a pending promise between steps, which 0.0.21
 * refuses. It moves next to the other models when the pin can take 0.0.22.
 *
 * Why it matters: a restart either re-sends a reply or skips one the user never got.
 *
 * Mutant (proven red): follower.ts deliveredThrough ignores what is owed and returns the log
 * head the screen reached, so a report claims a reply whose bubbles are not out yet.
 *
 * Bounds: one user message and one reply of two bubbles that streams, then settles; one platform
 * failure; at most two follows. Left out: reactions, notices, approvals and files.
 */

import { ConversationFollower } from "../../../../libs/shared/ts/src/bots/conversation/follower";
import type {
  DeliveryCursor,
  DeliveryReport,
  FollowSurface,
} from "../../../../libs/shared/ts/src/bots/conversation/follower.types";
import type {
  ConversationFrame,
  ScreenItem,
} from "../../../../libs/shared/ts/src/conversation/types";
import { installBuffer } from "../../harness/buffer";
import { installClock } from "../../harness/clock";
import {
  fireNextTimer,
  installTimers,
  type ModelTimer,
} from "../../harness/timers";

const AT = "2026-11-12T10:00:00+00:00";
const NOW_MS = Date.parse(AT);
const BUBBLES = ["one", "two"] as const;
const REPLY_SEQ = 2;
const MAX_FOLLOWS = 2;

const userItem = {
  kind: "user",
  id: "u1",
  seq: 1,
  at: AT,
  message: { kind: "user_message", id: "u1", text: "hi", surface: "discord" },
} as unknown as ScreenItem;

const replyItem = (settled: boolean): ScreenItem =>
  ({
    kind: "reply",
    id: "r1",
    seq: REPLY_SEQ,
    at: AT,
    bubbles: settled ? [...BUBBLES] : [BUBBLES[0]],
    tool_data: [],
    timeline: { steps: [], cards: [], progress: null },
    follow_up_actions: [],
    image: null,
    pinned: false,
    quote: null,
    outcome: settled ? "answered" : null,
    failure: null,
    failure_line: null,
    narrates: [],
    retry_target: null,
    files: [],
  }) as unknown as ScreenItem;

/** What the server streams: the screen, the reply as it starts, then settled, then idle. */
const STREAM: ConversationFrame[] = [
  { kind: "screen", items: [userItem], head: 1 } as ConversationFrame,
  {
    kind: "screen_insert",
    item: replyItem(false),
    head: REPLY_SEQ,
  } as ConversationFrame,
  {
    kind: "screen_update",
    item: replyItem(true),
    head: REPLY_SEQ,
  } as ConversationFrame,
  {
    kind: "state",
    head: REPLY_SEQ,
    display: "idle",
    work: [],
  } as ConversationFrame,
];

let sent: string[] = [];
let failNextSend = false;
let failureUsed = false;
let follows = 1;
let frame = 0;
let rendering = false;
/** What GAIA's API holds: the last report any follow made. */
let server: DeliveryCursor = {
  delivered_seq: 0,
  partial_reply: null,
  owed_reactions: [],
};
let lastSeq = 0;
let wentBack = false;
let claimedOwed = false;

const surface = {
  send: async (text: string) => {
    if (failNextSend) {
      failNextSend = false;
      throw new Error("platform unavailable");
    }
    sent = [...sent, text];
    return { id: `m${sent.length}`, edit: async () => undefined };
  },
  reopen: () => ({
    id: "m0",
    edit: async () => undefined,
    delete: async () => undefined,
  }),
  react: async () => "placed",
  startTyping: () => () => undefined,
  sendFile: async () => undefined,
  sendNotice: async () => undefined,
  sendPhoto: async () => undefined,
  windowClosed: async () => false,
  requester: {
    sendNotice: async () => undefined,
    sendPhoto: async () => undefined,
  },
  links: { pricing: "https://heygaia.io/pricing" },
} as unknown as FollowSurface;

/** The follower reports; the API keeps it, and the rule is checked on what it names. */
const record = async (report: DeliveryReport) => {
  if (report.delivered_seq < lastSeq) wentBack = true;
  lastSeq = Math.max(lastSeq, report.delivered_seq);
  if (report.delivered_seq >= REPLY_SEQ && !sent.includes(BUBBLES[1]))
    claimedOwed = true;
  server = {
    delivered_seq: report.delivered_seq,
    partial_reply: report.partial_reply,
    owed_reactions: [],
  };
};

const startFollow = (from: DeliveryCursor) => {
  const follower = new ConversationFollower(
    {
      floor: from.delivered_seq,
      partialReply: from.partial_reply,
      owedReactions: from.owed_reactions,
      placedReactions: [],
      record,
    },
    { editIntervalMs: 0, streaming: false, platform: "discord" },
    surface,
    "c1",
  );
  follower.expect(1);
  return follower;
};

const timers: ModelTimer[] = [];
installBuffer();
installClock(() => NOW_MS);
installTimers(timers);
let follower = startFollow(server);

/** The stream's next frame reaches the follower. */
export const deliver = () => {
  if (rendering || frame >= STREAM.length || follower.deliveryFailed) return;
  const next = STREAM[frame];
  frame += 1;
  rendering = true;
  follower
    .apply(next)
    .catch(() => undefined)
    .finally(() => {
      rendering = false;
    });
};

/** The pause between bubbles ends. */
export const pauseEnds = () => {
  fireNextTimer(timers);
};

export const platformFailsNextSend = () => {
  if (failureUsed) return;
  failureUsed = true;
  failNextSend = true;
};

/** The follow ends; a new one starts from the cursor the API holds and opens on the screen again. */
export const followRestarts = () => {
  if (rendering || follows >= MAX_FOLLOWS) return;
  follows += 1;
  frame = 0;
  follower.close();
  follower = startFollow(server);
};

export const cursorNeverMovesBack = () => !wentBack;

export const cursorNeverClaimsAnOwedReply = () => !claimedOwed;
