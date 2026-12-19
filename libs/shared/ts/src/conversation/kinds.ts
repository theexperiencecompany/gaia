import type { WorkItem } from "../api/generated";

/**
 * The names a conversation's frames and screen items carry, apart from the zod schemas that
 * parse them, so the reducers (view, selectors, the bot follower) load without the parser.
 */

export const FRAME_KIND = {
  SCREEN: "screen",
  SCREEN_INSERT: "screen_insert",
  SCREEN_UPDATE: "screen_update",
  SCREEN_PATCH: "screen_patch",
  REPLY_DELTA: "reply_delta",
  RETRACT: "retract",
  STATE: "state",
  CONVERSATION_UPDATED: "conversation_updated",
} as const;

export const DISPLAY_STATE = {
  IDLE: "idle",
  THINKING: "thinking",
  WORKING: "working",
  AWAITING_APPROVAL: "awaiting_approval",
} as const;

export const SCREEN_ITEM_KIND = {
  USER: "user",
  REPLY: "reply",
  WORK: "work",
  NOTICE: "notice",
  WORKFLOW_FIRED: "workflow_fired",
  TODO_WOKE: "todo_woke",
} as const;

export const WORK_STATUS = {
  RUNNING: "running",
  AWAITING_APPROVAL: "awaiting_approval",
  DONE: "done",
  FAILED: "failed",
  CANCELLED: "cancelled",
  LOST: "lost",
} as const satisfies Record<string, WorkItem["status"]>;

/** Work whose cards are still streaming onto its item. */
export const LIVE_WORK_STATUS: ReadonlySet<string> = new Set([
  WORK_STATUS.RUNNING,
  WORK_STATUS.AWAITING_APPROVAL,
]);
