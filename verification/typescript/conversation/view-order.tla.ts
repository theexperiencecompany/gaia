/**
 * Rules for the client's copy of a conversation when frames arrive late, twice or out of order:
 * 1. (shared_conversation.retracted_attempt_stays_gone) Deltas of a retracted attempt never bring
 *    its draft back.
 * 2. (shared_conversation.state_never_goes_back) A state frame older than the one held never
 *    moves the display back, for example from idle to thinking after the turn finished.
 *
 * Covers libs/shared/ts/src/conversation/view.ts (applyFrame: retract at :155 and the closed
 * check in applyDelta at :109, state at :184, applyPage at :204). A discarded attempt's text
 * would reappear above its retry, and a finished turn would show GAIA thinking again. The
 * server's head names the log position, so a state frame of head N always carries the display
 * the log had at N (displayAt), which is what the model checks the view against.
 *
 * Mutants (confirmed to fail): (a) `frame.head < view.head` -> `frame.head > view.head` at
 * view.ts:185; (b) drop the `isClosed(view, frame)` line at view.ts:110.
 *
 * Bounds: state frames for heads 1-3 and page reads at those heads, deltas of two attempts
 * (indexes 0 and 1), a retract of each attempt; five events, any order, repeats allowed.
 */
import type {
  ConversationFrame,
  DisplayState,
} from "../../../libs/shared/ts/src/conversation/types";
import {
  applyFrame,
  applyPage,
  EMPTY_CONVERSATION_VIEW,
} from "../../../libs/shared/ts/src/conversation/view";

type Head = 1 | 2 | 3;
type Attempt = "a1" | "a2";
const MAX_EVENTS = 5;

/** The display the log had at each head. */
const displayAt = (head: number): DisplayState =>
  (["idle", "thinking", "working", "idle"] as const)[head];

let view = EMPTY_CONVERSATION_VIEW;
let events = 0;
/** Ghost: the newest state head a frame or page carried, and the attempts a retract named. */
let newestHead = 0;
let retracted: Attempt[] = [];

const stateFrame = (head: Head) =>
  ({
    kind: "state",
    head,
    display: displayAt(head),
    work: [],
  }) as Extract<ConversationFrame, { kind: "state" }>;

/** A state frame arrives (maybe one the stream already passed). */
export const stateFrameArrives = (head: Head) => {
  if (events >= MAX_EVENTS) return;
  events += 1;
  newestHead = Math.max(newestHead, head);
  view = applyFrame(view, stateFrame(head)).view;
};

/** A page read (load or sync) lands, carrying the state it was read at. */
export const pageArrives = (head: Head) => {
  if (events >= MAX_EVENTS) return;
  events += 1;
  newestHead = Math.max(newestHead, head);
  view = applyPage(view, [], stateFrame(head));
};

export const deltaArrives = (attempt: Attempt, index: 0 | 1) => {
  if (events >= MAX_EVENTS) return;
  events += 1;
  view = applyFrame(view, {
    kind: "reply_delta",
    attempt_id: attempt,
    reply_id: "r1",
    index,
    payload: { type: "bubble_text", bubble: 0, text: "x" },
  } as ConversationFrame).view;
};

/** The server discards an attempt. */
export const retractArrives = (attempt: Attempt) => {
  if (events >= MAX_EVENTS) return;
  events += 1;
  retracted = [...retracted, attempt];
  view = applyFrame(view, {
    kind: "retract",
    attempt_id: attempt,
  } as ConversationFrame).view;
};

export const retractedAttemptsStayGone = () =>
  !view.drafts.some((draft) => retracted.includes(draft.attemptId as Attempt));

export const displayFollowsNewestState = () =>
  view.head === newestHead && view.display === displayAt(newestHead);
