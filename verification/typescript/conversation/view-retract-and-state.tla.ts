/**
 * Rules for the client's copy of a conversation (web, desktop, bots):
 * 1. shared_conversation.retracted_attempt_stays_gone: once an attempt is retracted, no delta
 *    of it brings its draft back, however late or often the delta arrives.
 * 2. shared_conversation.state_never_goes_back: a state frame older than the one held never
 *    moves the display back (from idle to thinking), whether it comes from the stream or a page.
 *
 * Covers libs/shared/ts/src/conversation/view.ts (applyFrame for reply_delta, retract and
 * state; applyPage's state), driven by a server that streams one attempt's two deltas, retracts
 * it and streams a retry's delta, and by states for three log heads. Frames reach the view in
 * any order and any number of times: the stream reopens and replays, and page reads land
 * between frames.
 *
 * Why it matters: text from a discarded attempt reappearing above the retry, or a finished
 * turn showing GAIA thinking again.
 *
 * Mutants (proven red): view.ts retract() leaves the draft in drafts; the state frame drops its
 * `frame.head < view.head` guard.
 *
 * Bounds: attempts a1 (retracted) and a2; states at heads 1 to 3. Left out: item frames
 * (conversation/view.tla.ts covers them).
 */

import type {
  ConversationFrame,
  ConversationView,
} from "../../../libs/shared/ts/src/conversation/types";
import {
  applyFrame,
  applyPage,
  EMPTY_CONVERSATION_VIEW,
} from "../../../libs/shared/ts/src/conversation/view";

type Head = 1 | 2 | 3;
type Display = "thinking" | "working" | "idle";

/** What the server's state is at each log head. */
const DISPLAY_AT: Record<Head, Display> = {
  1: "thinking",
  2: "working",
  3: "idle",
};

const delta = (attempt: string, index: number): ConversationFrame =>
  ({
    kind: "reply_delta",
    attempt_id: attempt,
    reply_id: "r1",
    index,
    payload: { type: "bubble_text", bubble: 0, text: "x" },
  }) as ConversationFrame;

const RETRACT_A1 = {
  kind: "retract",
  attempt_id: "a1",
} as ConversationFrame;

/** The frames the server published for the attempts, in order. */
const ATTEMPT_FRAMES: ConversationFrame[] = [
  delta("a1", 0),
  delta("a1", 1),
  RETRACT_A1,
  delta("a2", 0),
];

const stateAt = (head: Head) =>
  ({
    kind: "state",
    head,
    display: DISPLAY_AT[head],
    work: [],
  }) as Extract<ConversationFrame, { kind: "state" }>;

let view: ConversationView = EMPTY_CONVERSATION_VIEW;
let published = 0;
let retractSeen = false;
let newestHead = 0;

/** The server publishes the next attempt frame. */
export const serverPublishes = () => {
  if (published < ATTEMPT_FRAMES.length) published += 1;
};

/** The view takes an attempt frame the server published, new or again. */
export const attemptFrameArrives = (index: 0 | 1 | 2 | 3) => {
  if (index >= published) return;
  const frame = ATTEMPT_FRAMES[index];
  view = applyFrame(view, frame).view;
  if (frame === RETRACT_A1) retractSeen = true;
};

/** A state frame reaches the view over the stream. */
export const stateFrameArrives = (head: Head) => {
  view = applyFrame(view, stateAt(head)).view;
  newestHead = Math.max(newestHead, head);
};

/** A page read lands with the server's state at a head. */
export const pageReadArrives = (head: Head) => {
  view = applyPage(view, [], stateAt(head));
  newestHead = Math.max(newestHead, head);
};

export const retractedAttemptHasNoDraft = () =>
  !retractSeen || !view.drafts.some((draft) => draft.attemptId === "a1");

export const displayIsTheNewestStateSeen = () =>
  newestHead === 0 ||
  (view.head === newestHead && view.display === DISPLAY_AT[newestHead as Head]);
