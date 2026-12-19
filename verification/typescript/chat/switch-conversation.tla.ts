/**
 * Rule (web_chat.switch_never_shows_other_reply): switching conversations never shows a
 * reply, draft or loading line that belongs to the previous one.
 *
 * Covers libs/shared/ts/src/conversation/liveStore.ts (queueSend, applyFrames, applyPage,
 * discard, liveConversation) read through the selectors the chat screen uses
 * (conversation/selectors.ts screenRows, sendingLoadingRow; apps/web useLiveChat.ts:53).
 * Two conversations are live at once in one store, frames for either arrive at any time,
 * and the screen opens either one; what is on screen is read for the open conversation only.
 *
 * Why it matters: a reply in the wrong chat reads as GAIA mixing up conversations.
 *
 * Mutant (proven red): liveStore.ts queueSend writes the send under conversation "A" whatever
 * id it was queued for. Red in 3 states: sendIn("B") puts B's message on A's screen.
 *
 * Bounds: conversations A and B; per conversation one send, one acceptance, one reply
 * with one streaming delta that later settles.
 */

import { createLiveConversationStore } from "../../../libs/shared/ts/src/conversation/liveStore";
import {
  screenRows,
  sendingLoadingRow,
} from "../../../libs/shared/ts/src/conversation/selectors";
import type { ConversationFrame } from "../../../libs/shared/ts/src/conversation/types";

type Conv = "A" | "B";
const CONVS: Conv[] = ["A", "B"];

const { liveConversation, useLiveConversationStore } =
  createLiveConversationStore<{
    body: { message_id: string; text: string };
    failed: boolean;
  }>();
const store = useLiveConversationStore.getState();

const userId = (c: Conv) => `${c}-u1`;
const replyId = (c: Conv) => `${c}-r1`;

const sent: Record<Conv, boolean> = { A: false, B: false };
const accepted: Record<Conv, boolean> = { A: false, B: false };
const replying: Record<Conv, boolean> = { A: false, B: false };
const settled: Record<Conv, boolean> = { A: false, B: false };
const head: Record<Conv, number> = { A: 0, B: 0 };
let shown: Conv = "A";

const userItem = (c: Conv) => ({
  kind: "user",
  id: userId(c),
  seq: 1,
  at: "t",
});
const replyItem = (c: Conv) => ({
  kind: "reply",
  id: replyId(c),
  seq: 2,
  at: "t",
  bubbles: [""],
  outcome: settled[c] ? "answered" : null,
});
const frame = (value: unknown) => value as ConversationFrame;

/** The server follows every step with the state it is in: working until the reply settles. */
const stateFrame = (c: Conv) =>
  frame({
    kind: "state",
    head: head[c],
    display: settled[c] ? "idle" : "thinking",
    work: [],
  });

export const sendIn = (c: Conv) => {
  if (sent[c]) return;
  sent[c] = true;
  store.queueSend(c, {
    body: { message_id: userId(c), text: "hi" },
    failed: false,
  });
};

export const serverAccepts = (c: Conv) => {
  if (!sent[c] || accepted[c]) return;
  accepted[c] = true;
  head[c] += 1;
  store.applyFrames(c, [
    frame({ kind: "screen_insert", item: userItem(c), head: head[c] }),
    stateFrame(c),
  ]);
};

export const serverStartsReply = (c: Conv) => {
  if (!accepted[c] || replying[c]) return;
  replying[c] = true;
  head[c] += 1;
  store.applyFrames(c, [
    frame({ kind: "screen_insert", item: replyItem(c), head: head[c] }),
    frame({
      kind: "reply_delta",
      attempt_id: `${c}-a1`,
      reply_id: replyId(c),
      index: 0,
      payload: { type: "bubble_text", bubble: 0, text: "a" },
    }),
    stateFrame(c),
  ]);
};

export const serverSettles = (c: Conv) => {
  if (!replying[c] || settled[c]) return;
  settled[c] = true;
  head[c] += 1;
  store.applyFrames(c, [
    frame({ kind: "screen_update", item: replyItem(c), head: head[c] }),
    stateFrame(c),
  ]);
};

export const open = (c: Conv) => {
  shown = c;
};

const rowIds = (c: Conv): string[] =>
  screenRows(liveConversation(c).view).flatMap((row) => {
    if (row.kind === "item") return [row.item.id];
    if (row.kind === "pending") return [row.send.id];
    return row.draft.replyId ? [row.draft.replyId] : [];
  });

/** Everything on screen for the open conversation carries that conversation's own ids. */
export const screenHoldsOnlyOpenConversation = () =>
  rowIds(shown).every((id) => id.startsWith(`${shown}-`)) &&
  CONVS.every(
    (c) => c === shown || !rowIds(shown).some((id) => id.startsWith(`${c}-`)),
  );

/** The loading line shows only while the open conversation itself owes the user a reply. */
export const loadingOnlyWhenOpenOwes = () => {
  const live = liveConversation(shown);
  const row = sendingLoadingRow(live.view, live.sends);
  const owes = sent[shown] && !settled[shown];
  return !row.visible || owes;
};
