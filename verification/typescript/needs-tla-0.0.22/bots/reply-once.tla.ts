/**
 * Rule: every bubble of a settled reply reaches the chat exactly once, in order, however
 * the stream replays the screen and even when a platform send fails mid-reply and a new
 * follow starts again from the delivery cursor the old one recorded.
 *
 * Covers libs/shared/ts/src/bots/conversation/follower.ts (ConversationFollower: apply,
 * pastHistory, the reply's bubble sends and recordDelivered's cursor) on a platform that
 * sends a reply once it settles (Discord, WhatsApp). A new follow takes the last recorded
 * cursor, as followers.ts's reopen does after FollowInterrupted. Platform calls answer
 * at once, and the pause between bubbles ends when the model says; a failure is a send that throws.
 *
 * Needs tla 0.0.22: the pause between two bubbles is a pending promise between steps, which
 * 0.0.21 refuses; it moves next to the other models when the pin can take 0.0.22 (2026-12-21).
 *
 * Bounds: one user message and a reply of two bubbles; one platform failure; two follows.
 * Loads the bot logger through loader/register.mjs's node:crypto shim.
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
import { installClock } from "../../harness/clock";
import {
  fireNextTimer,
  installTimers,
  type ModelTimer,
} from "../../harness/timers";

const AT = "2026-11-12T10:00:00+00:00";
/** A non-streaming platform sends once a reply settles; no edit throttle reads the clock's passing. */
const NOW_MS = Date.parse(AT);
const BUBBLES = ["one", "two"] as const;
const MAX_FOLLOWS = 2;

const userItem = {
  kind: "user",
  id: "u1",
  seq: 1,
  at: AT,
  message: { kind: "user_message", id: "u1", text: "hi", surface: "discord" },
} as unknown as ScreenItem;

const replyItem = {
  kind: "reply",
  id: "r1",
  seq: 2,
  at: AT,
  bubbles: [...BUBBLES],
  tool_data: [],
  timeline: { steps: [], cards: [], progress: null },
  follow_up_actions: [],
  image: null,
  pinned: false,
  quote: null,
  outcome: "answered",
  failure: null,
  failure_line: null,
  narrates: [],
  retry_target: null,
  files: [],
} as unknown as ScreenItem;

/** What the server streams: the screen, then the idle state at its head. */
const SCREEN: ConversationFrame[] = [
  {
    kind: "screen",
    items: [userItem, replyItem],
    head: 2,
  } as ConversationFrame,
  { kind: "state", head: 2, display: "idle", work: [] } as ConversationFrame,
];

let sent: string[] = [];
let failNextSend = false;
let failureUsed = false;
let follows = 1;
let frame = 0;
/** A frame still rendering: followers.ts's consume loop awaits apply before it reads the next frame or asks finished. */
let rendering = false;
let cursor: DeliveryCursor = {
  delivered_seq: 0,
  partial_reply: null,
  owed_reactions: [],
};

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

const startFollow = (from: DeliveryCursor) => {
  const follower: ConversationFollower = new ConversationFollower(
    {
      floor: from.delivered_seq,
      partialReply: from.partial_reply,
      owedReactions: from.owed_reactions,
      placedReactions: [],
      record: async (_report: DeliveryReport) => {
        cursor = follower.delivered;
      },
    },
    { editIntervalMs: 0, streaming: false, platform: "discord" },
    surface,
    "c1",
  );
  follower.expect(1);
  return follower;
};

/** The pause between a reply's bubbles, and each platform call's timeout, which never fires as every call answers. */
const timers: ModelTimer[] = [];
installClock(() => NOW_MS);
installTimers(timers);
let follower = startFollow(cursor);

export const deliver = () => {
  if (rendering || frame >= SCREEN.length || follower.deliveryFailed) return;
  const next = SCREEN[frame];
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

/** The failed follow ends; a new one starts from the cursor it recorded and opens on the screen again. */
export const followRestarts = () => {
  if (rendering || !follower.deliveryFailed || follows >= MAX_FOLLOWS) return;
  follows += 1;
  frame = 0;
  follower.close();
  follower = startFollow(cursor);
};

/** What reached the chat is the reply's first bubbles, in order, none twice. */
export const sentInOrderOnce = () =>
  sent.length <= BUBBLES.length &&
  sent.every((text, index) => text === BUBBLES[index]);

export const finishedFollowSentEveryBubble = () =>
  rendering || !follower.finished || sent.length === BUBBLES.length;
