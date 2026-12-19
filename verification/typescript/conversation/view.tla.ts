/**
 * Rules for the client's copy of a conversation (web, desktop, bots):
 * 1. The view only ever shows a copy of an item the server actually held: a patch
 *    applies only to the copy it was written against (patched[id] === base).
 * 2. A message this device sent shows exactly once: as a pending send until the
 *    server's screen holds it, then as the item, never both and never neither.
 * 3. Once a reply's settled item is on screen, no streaming draft of it remains,
 *    so its text never shows twice.
 *
 * Covers libs/shared/ts/src/conversation/view.ts (applyFrame, applyPage,
 * addPendingSend, withItems) and patch.ts (applyChanges), driven by a server that
 * publishes the frames libs/shared/py/conversation_wire.py defines, over a
 * connection that can drop at any point and reopens on the whole screen, while
 * page reads (load, sync) land at any time.
 *
 * Bounds and what is left out: one sent message, one reply whose text grows by one
 * patch and one delta, then settles; at most two frames in flight. A
 * reconnect always opens on the whole screen (the resume-after-head path sends a
 * subset of the same frames). The server always names reply_id on a delta, as
 * step.py's Attempt does.
 */

import type {
  ConversationFrame,
  ConversationView,
  ScreenItem,
} from "../../../libs/shared/ts/src/conversation/types";
import {
  addPendingSend,
  applyFrame,
  applyPage,
  EMPTY_CONVERSATION_VIEW,
} from "../../../libs/shared/ts/src/conversation/view";

const SENT_ID = "u1";
const REPLY_ID = "r1";
const ATTEMPT_ID = "a1";
/** Every text the server's reply item holds, in order; patches append one letter. */
const TEXTS = ["", "a"] as const;
const DELTA_TEXTS = ["a"] as const;
const MAX_IN_FLIGHT = 2;

/** Server side: what the log holds. */
let accepted = false;
let replyStarted = false;
let version = 0;
let settled = false;
let deltas = 0;
let head = 0;

/** The connection: frames in flight and how many patches it sent since the reply's last whole copy. */
let open = false;
let inFlight: ConversationFrame[] = [];
let basesSent = 0;

/** Client side. */
let view: ConversationView = EMPTY_CONVERSATION_VIEW;
let sent = false;

const userItem = (): ScreenItem =>
  ({ kind: "user", id: SENT_ID, seq: 1, at: "t" }) as unknown as ScreenItem;

const replyItem = (): ScreenItem =>
  ({
    kind: "reply",
    id: REPLY_ID,
    seq: 2,
    at: "t",
    bubbles: [TEXTS[version]],
    outcome: settled ? "answered" : null,
  }) as unknown as ScreenItem;

const serverItems = (): ScreenItem[] => [
  ...(accepted ? [userItem()] : []),
  ...(replyStarted ? [replyItem()] : []),
];

const stateFrame = () =>
  ({
    kind: "state",
    head,
    display: "idle",
    work: [],
  }) as Extract<ConversationFrame, { kind: "state" }>;

const deltaFrame = (index: number): ConversationFrame =>
  ({
    kind: "reply_delta",
    attempt_id: ATTEMPT_ID,
    reply_id: REPLY_ID,
    index,
    payload: { type: "bubble_text", bubble: 0, text: DELTA_TEXTS[index] },
  }) as ConversationFrame;

const canPublish = () => !open || inFlight.length < MAX_IN_FLIGHT;

const publish = (frame: ConversationFrame) => {
  if (open) inFlight = [...inFlight, frame];
};

/** The item went out whole: the next patch is written against it. */
const sentWhole = (frame: ConversationFrame) => {
  publish(frame);
  basesSent = 0;
};

export const clientSends = () => {
  if (sent) return;
  sent = true;
  view = addPendingSend(view, { id: SENT_ID, text: "hi" });
};

export const serverAccepts = () => {
  if (!sent || accepted || !canPublish()) return;
  accepted = true;
  head += 1;
  publish({
    kind: "screen_insert",
    item: userItem(),
    head,
  } as ConversationFrame);
};

export const serverStartsReply = () => {
  if (!accepted || replyStarted || !canPublish()) return;
  replyStarted = true;
  head += 1;
  sentWhole({
    kind: "screen_insert",
    item: replyItem(),
    head,
  } as ConversationFrame);
};

export const serverStreamsDelta = () => {
  if (!replyStarted || settled || deltas >= DELTA_TEXTS.length || !canPublish())
    return;
  publish(deltaFrame(deltas));
  deltas += 1;
};

export const serverPatchesReply = () => {
  if (!replyStarted || version >= TEXTS.length - 1 || !canPublish()) return;
  version += 1;
  head += 1;
  publish({
    kind: "screen_patch",
    id: REPLY_ID,
    base: basesSent,
    head,
    changes: [
      { op: "append", path: ["bubbles", 0], value: TEXTS[version].slice(-1) },
    ],
  } as ConversationFrame);
  basesSent += 1;
};

export const serverSettlesReply = () => {
  if (!replyStarted || settled || !canPublish()) return;
  settled = true;
  head += 1;
  sentWhole({
    kind: "screen_update",
    item: replyItem(),
    head,
  } as ConversationFrame);
};

/** Opening a connection sends the whole screen, then the open attempt's deltas so far. */
export const connect = () => {
  if (open) return;
  open = true;
  inFlight = [];
  sentWhole({
    kind: "screen",
    items: serverItems(),
    head,
  } as ConversationFrame);
  if (replyStarted && !settled)
    for (let index = 0; index < deltas; index += 1) publish(deltaFrame(index));
};

export const connectionDrops = () => {
  if (!open) return;
  open = false;
  inFlight = [];
};

/** The follower hands each frame to the view; one it cannot apply reopens the stream. */
export const deliver = () => {
  if (inFlight.length === 0) return;
  const [frame, ...rest] = inFlight;
  inFlight = rest;
  const outcome = applyFrame(view, frame);
  view = outcome.view;
  if (outcome.status !== "applied") {
    open = false;
    inFlight = [];
  }
};

export const pageRead = () => {
  if (!accepted) return;
  view = applyPage(view, serverItems(), stateFrame());
};

const shownReply = () => view.items.find((item) => item.id === REPLY_ID);

export const showsOnlyServerCopies = () => {
  const reply = shownReply() as { bubbles: string[] } | undefined;
  if (!reply) return true;
  const index = TEXTS.indexOf(reply.bubbles[0] as (typeof TEXTS)[number]);
  return index !== -1 && index <= version;
};

export const sendShowsExactlyOnce = () => {
  if (!sent) return true;
  const pending = view.pending.some((send) => send.id === SENT_ID);
  const shown = view.items.some((item) => item.id === SENT_ID);
  return pending !== shown;
};

export const settledReplyHasNoDraft = () => {
  const reply = shownReply() as { outcome: string | null } | undefined;
  if (!reply || reply.outcome === null) return true;
  return !view.drafts.some((draft) => draft.replyId === REPLY_ID);
};
