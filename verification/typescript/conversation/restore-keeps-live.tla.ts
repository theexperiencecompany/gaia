/**
 * Rule (shared_conversation.restore_keeps_live): restoring a device's saved copy of a
 * conversation never overwrites one that is already live in this tab: its items and its
 * unsent messages stay what the stream and the user made them.
 *
 * Covers libs/shared/ts/src/conversation/liveStore.ts (restore, and applyPages' seeding of a
 * conversation it does not hold) beside the ways a conversation goes live: frames from the
 * stream, a message queued by the user, and discard. The saved copy is older than anything
 * live (one item and one send only it holds); a restore or a sync of saved pages can land
 * before or after any of them, any number of times.
 *
 * Why it matters: a reopened chat would flash back to an older screen, or lose a message the
 * user just sent.
 *
 * Mutants (proven red): restore() drops its `if (get().conversations[conversationId]) return`;
 * applyPages seeds every conversation from its saved copy (`seeded(saved)` without `??`).
 *
 * Bounds: one conversation; one live item, one live send, one saved item, one saved send.
 */

import type {
  SavedConversation,
  SavedPage,
} from "../../../libs/shared/ts/src/conversation/liveStore";
import { createLiveConversationStore } from "../../../libs/shared/ts/src/conversation/liveStore";
import type {
  ConversationFrame,
  ScreenItem,
} from "../../../libs/shared/ts/src/conversation/types";

interface Send {
  body: { message_id: string; text: string };
  failed: boolean;
}

const CONVERSATION = "c1";
const { useLiveConversationStore } = createLiveConversationStore<Send>();
const store = () => useLiveConversationStore.getState();

const userItem = (id: string, seq: number): ScreenItem =>
  ({ kind: "user", id, seq, at: "t" }) as unknown as ScreenItem;

const send = (id: string): Send => ({
  body: { message_id: id, text: id },
  failed: false,
});

/** What this device saved last session: an item and a send the live screen never held. */
const SAVED: SavedConversation<Send> = {
  items: [userItem("saved-item", 1)],
  head: 1,
  olderBefore: null,
  sends: { "saved-send": send("saved-send") },
};

const SAVED_PAGE: SavedPage<Send> = {
  conversationId: CONVERSATION,
  saved: SAVED,
  page: {
    items: [],
    state: { kind: "state", head: 1, display: "idle", work: [] },
  } as unknown as SavedPage<Send>["page"],
};

/** Every id the conversation shows or owes: its items, pending sends and queued sends. */
const idsHeld = (): string[] => {
  const live = store().conversations[CONVERSATION];
  if (!live) return [];
  return [
    ...live.view.items.map((item) => `item:${item.id}`),
    ...live.view.pending.map((pending) => `pending:${pending.id}`),
    ...Object.keys(live.sends).map((id) => `send:${id}`),
  ].sort();
};

const isPresent = () => store().conversations[CONVERSATION] !== undefined;

let framesTaken = false;
let sendQueued = false;

/** Set when a restore or a sync of saved pages found the conversation held and changed what it holds. */
let overwroteHeld = false;

const restoringOver = (restore: () => void) => {
  const before = isPresent() ? idsHeld().join() : null;
  restore();
  if (before !== null && idsHeld().join() !== before) overwroteHeld = true;
};

/** The stream's first frame makes the conversation live. */
export const framesArrive = () => {
  if (framesTaken) return;
  framesTaken = true;
  store().applyFrames(CONVERSATION, [
    {
      kind: "screen_insert",
      item: userItem("live-item", 2),
      head: 2,
    } as ConversationFrame,
  ]);
};

/** The user sends a message in the open conversation. */
export const userSends = () => {
  if (sendQueued) return;
  sendQueued = true;
  store().queueSend(CONVERSATION, send("live-send"));
};

/** The saved copy is restored, as the chat does when it opens. */
export const restoreSaved = () => {
  restoringOver(() => store().restore(CONVERSATION, SAVED));
};

/** A sync restores and pages many conversations in one write. */
export const syncSavedPages = () => {
  restoringOver(() => store().applyPages([SAVED_PAGE]));
};

/** The conversation is forgotten, so a restore may seed it again. */
export const discardConversation = () => {
  store().discard(CONVERSATION);
};

export const restoreNeverReplacesWhatIsHeld = () => !overwroteHeld;
