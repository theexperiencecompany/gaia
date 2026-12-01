import type { UserItem } from "../api/generated";
import { ToolTimelineSchema } from "./entries";
import founderFrames from "./fixtures/c41f18c5.frames.json";
import { parseConversationEvent } from "./frames";
import type {
  ConversationFrame,
  DisplayState,
  LiveTask,
  ScreenItem,
} from "./types";

/** Builders for conversation frames in tests, shaped as parseConversationEvent returns their frames. */

const AT = "2026-11-12T10:00:00+00:00";

/** Parse a frame the way a client does, from the JSON the server sends. */
export function parsedFrame(event: unknown): ConversationFrame {
  const parsed = parseConversationEvent(JSON.stringify(event));
  if (!parsed.ok) throw new Error(JSON.stringify(parsed.error));
  return parsed.frame;
}

/**
 * The founder's conversation c41f18c5 (three sends, a hand-off, a quick answer, a
 * thank-you, the work's result) as the server streams it: its screen patches, from
 * apps/api's test_screen, which fails when they drift.
 */
export const founderConversationFrames = (): ConversationFrame[] =>
  founderFrames.map(parsedFrame);

const userMessageEntry = (id: string, text: string) => ({
  kind: "user_message",
  id,
  text,
  surface: "web",
});

/** A user item, its message filled in with the defaults the server's model gives it. */
export function userItem(
  id: string,
  seq: number,
  text = `text of ${id}`,
): ScreenItem {
  const frame = parsedFrame({
    frame: {
      kind: "screen_insert",
      item: {
        kind: "user",
        id,
        seq,
        at: AT,
        message: userMessageEntry(id, text),
      },
      head: seq,
    },
  });
  if (frame.kind !== "screen_insert") throw new Error(frame.kind);
  return frame.item;
}

/** A work item as the stream delivers it. */
type Work = Extract<ScreenItem, { kind: "work" }>;

const NO_TIMELINE = { steps: [], cards: [], progress: null };

/** The timeline the server folds one grouped tool's cards to: one card holding every call's data, in order. */
export const groupedTimeline = (
  cards: readonly { tool_name: string; data: unknown }[],
): Extract<ScreenItem, { kind: "reply" }>["timeline"] => {
  const [first] = cards;
  if (!first) return NO_TIMELINE;
  return ToolTimelineSchema.parse({
    steps: [],
    cards: [
      {
        key: `grouped-${first.tool_name}`,
        card: {
          tool_name: first.tool_name,
          tool_category: "",
          data: cards.map((card) => card.data),
          timestamp: null,
        },
      },
    ],
    progress: null,
  });
};

/** A reply item of one bubble, or of the bubbles given; outcome null while it is still being written. */
export const replyItem = (
  id: string,
  seq: number,
  text: string | string[],
  outcome: string | null = null,
): Extract<ScreenItem, { kind: "reply" }> => ({
  kind: "reply",
  id,
  seq,
  at: AT,
  bubbles: Array.isArray(text) ? text : text ? [text] : [],
  tool_data: [],
  timeline: NO_TIMELINE,
  follow_up_actions: [],
  image: null,
  pinned: false,
  quote: null,
  outcome: outcome as Extract<ScreenItem, { kind: "reply" }>["outcome"],
  failure: null,
  failure_line: null,
  narrates: [],
  retry_target: null,
  files: [],
});

/** A notice item: a proactive message delivered outside a reply. */
export const noticeItem = (
  id: string,
  seq: number,
  text: string,
): Extract<ScreenItem, { kind: "notice" }> => ({
  kind: "notice",
  id,
  seq,
  at: AT,
  bubbles: [text],
  tool_data: [],
  timeline: NO_TIMELINE,
  follow_up_actions: [],
  image_url: null,
});

/** A patch at the log head given; by default the head its item's own entry was logged at. */
export const insertFrame = (
  item: ScreenItem,
  head = item.seq,
): ConversationFrame => ({ kind: "screen_insert", item, head });

export const updateFrame = (
  item: ScreenItem,
  head = item.seq,
): ConversationFrame => ({ kind: "screen_update", item, head });

type Changes = Extract<ConversationFrame, { kind: "screen_patch" }>["changes"];

/** What changed in an item the connection already sent, at the log head given; base counts the patches it was sent before. */
export const patchFrame = (
  id: string,
  changes: Changes,
  head: number,
  base = 0,
): ConversationFrame => ({ kind: "screen_patch", id, base, changes, head });

/** What changed in a reply's timeline since the attempt's last cards, as wire 2 sends its cards. */
export const timelineDelta = (
  attemptId: string,
  replyId: string | null,
  index: number,
  changes: Changes,
): ConversationFrame => ({
  kind: "reply_delta",
  attempt_id: attemptId,
  reply_id: replyId,
  index,
  payload: { type: "timeline", changes },
});

type HeldCards = Extract<ConversationFrame, { kind: "screen" }>["held_cards"];

/** A screen at the log head given; heldCards as a resumed screen names them for work it sends. */
export const screenFrame = (
  items: ScreenItem[],
  head = Math.max(0, ...items.map((item) => item.seq)),
  heldCards: HeldCards = {},
): ConversationFrame => ({
  kind: "screen",
  items,
  held_cards: heldCards,
  head,
});

export const replyDelta = (
  attemptId: string,
  replyId: string | null,
  index: number,
  text: string,
  bubble = 0,
): ConversationFrame => ({
  kind: "reply_delta",
  attempt_id: attemptId,
  reply_id: replyId,
  index,
  payload: { type: "bubble_text", bubble, text },
});

/** A tool-call progress card, as work streams it and as items carry it. */
export const toolCallCard = (callId: string, message: string) => ({
  tool_name: "tool_calls_data",
  tool_category: "gmail",
  data: { tool_name: "send", tool_call_id: callId, message },
  timestamp: AT,
});

export const retractFrame = (attemptId: string): ConversationFrame => ({
  kind: "retract",
  attempt_id: attemptId,
});

export const liveTask = (
  taskId: string,
  awaitingApproval = false,
): LiveTask => ({
  task_id: taskId,
  awaiting_approval: awaitingApproval,
});

export const stateFrame = (
  head: number,
  display: DisplayState,
  work: LiveTask[] = [],
): ConversationFrame => ({ kind: "state", head, display, work });

/** A user item whose message carries the given fields: a platform id, a reaction, files. */
export function userItemWith(
  id: string,
  seq: number,
  message: Partial<UserItem["message"]>,
): UserItem {
  const item = userItem(id, seq);
  if (item.kind !== "user") throw new Error(item.kind);
  return { ...item, message: { ...item.message, ...message } };
}

/** An approval a work item waits on. */
export const approvalAsked = (
  taskId: string,
  approvalId: string,
  headline: string,
  expiresAt: string | null = null,
  described: Partial<Work["asking"][number]["description"]> = {},
): Work["asking"][number] => ({
  kind: "approval_requested",
  id: `${approvalId}:asked`,
  task_id: taskId,
  approval_id: approvalId,
  description: {
    action: headline,
    headline,
    question: null,
    confirm: "do it",
    details: [],
    changes: [],
    change_note: null,
    ...described,
  },
  expires_at: expiresAt,
  tool_call_id: `call-${approvalId}`,
  gated_tool_name: "GMAIL_SEND_EMAIL",
  integration_name: null,
  args_preview: {},
  auto_reason: null,
  always_asks: false,
  number: null,
});

/** The card the screen shows for an approval, as it stands now. */
export const approvalCard = (
  request: Work["asking"][number],
  status: Work["approvals"][number]["data"]["status"],
): Work["approvals"][number] => ({
  tool_name: "approval_request",
  tool_category: "hil",
  timestamp: AT,
  data: {
    approval_id: request.approval_id,
    tool_call_id: request.tool_call_id,
    gated_tool_name: request.gated_tool_name,
    integration_name: request.integration_name,
    description: request.description,
    args_preview: request.args_preview,
    status,
    outcome: null,
    feedback: null,
    auto_reason: null,
  },
});

export const workItem = (
  taskId: string,
  seq: number,
  status: Work["status"],
  asking: Work["asking"] = [],
  askedSeq = asking.length > 0 ? seq : 0,
): Work => ({
  kind: "work",
  id: `work:${taskId}`,
  seq,
  at: AT,
  task_id: taskId,
  status,
  asking,
  asked_seq: askedSeq,
  approvals: [],
  handoff: null,
  tool_data: [],
  timeline: NO_TIMELINE,
  image: null,
  retry_target: null,
});
