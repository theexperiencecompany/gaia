import type {
  FileData,
  Reaction,
  ReplyToMessageData,
  SelectedWorkflowDataOutput,
  TimelineCard,
  TodoRunWake,
  ToolTimeline,
} from "@gaia/shared/api/generated";
import {
  type ConversationView,
  LIVE_WORK_STATUS,
  REPLY_OUTCOME,
  SCREEN_ITEM_KIND,
  type ScreenItem,
  type ScreenRow,
  type StreamDraft,
  screenRows,
  WORK_STATUS,
} from "@gaia/shared/conversation";
import { describeTodoRunWake } from "@gaia/shared/todos";
import type { MobileSend } from "@/features/chat/live-store";

export type ChatListRow =
  | { type: "day"; id: string; label: string }
  | { type: "system"; id: string; label: string; at: string }
  | {
      type: "pending";
      id: string;
      text: string;
      failed: boolean;
      at: string;
      statusText?: string;
    }
  | {
      type: "user";
      id: string;
      text: string;
      quote: ReplyToMessageData | null;
      reaction: Reaction | null;
      pinned: boolean;
      at: string;
      files: readonly FileData[];
      wake: TodoRunWake | null;
      workflow: SelectedWorkflowDataOutput | null;
      statusText?: string;
    }
  | {
      type: "ai";
      id: string;
      bubbles: readonly string[];
      timeline: ToolTimeline;
      followUps: readonly string[];
      streaming: boolean;
      stopped: boolean;
      failureLine: string | null;
      canRetry: boolean;
      imageUrl: string | null;
      quote: ReplyToMessageData | null;
      at: string;
      isWork: boolean;
      statusText?: string;
    }
  | { type: "loading"; id: string; text: string };

type UserItem = Extract<ScreenItem, { kind: "user" }>;
type ReplyItem = Extract<ScreenItem, { kind: "reply" }>;
type WorkItem = Extract<ScreenItem, { kind: "work" }>;
type NoticeItem = Extract<ScreenItem, { kind: "notice" }>;

const STOPPED_WORK: ReadonlySet<string> = new Set([
  WORK_STATUS.CANCELLED,
  WORK_STATUS.LOST,
]);

function dayKey(date: Date): string {
  return `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`;
}

function dayLabel(date: Date, now: Date): string {
  if (dayKey(date) === dayKey(now)) return "Today";
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (dayKey(date) === dayKey(yesterday)) return "Yesterday";
  const options: Intl.DateTimeFormatOptions = {
    month: "short",
    day: "numeric",
  };
  if (date.getFullYear() !== now.getFullYear()) options.year = "numeric";
  return date.toLocaleDateString(undefined, options);
}

function pendingRow(
  send: { id: string; text: string },
  sends: Readonly<Record<string, MobileSend>>,
  now: Date,
): ChatListRow {
  const queued = sends[send.id];
  return {
    type: "pending",
    id: send.id,
    text: send.text,
    failed: queued?.failed ?? false,
    at: queued?.sentAt ?? now.toISOString(),
  };
}

function draftRow(draft: StreamDraft, now: Date): ChatListRow {
  return {
    type: "ai",
    id: draft.replyId ?? `draft:${draft.attemptId}`,
    bubbles: draft.content.bubbles,
    timeline: draft.content.timeline,
    followUps: draft.content.follow_up_actions ?? [],
    streaming: true,
    stopped: false,
    failureLine: null,
    canRetry: false,
    imageUrl: null,
    quote: null,
    at: now.toISOString(),
    isWork: false,
  };
}

function userRow(item: UserItem): ChatListRow {
  const message = item.message;
  return {
    type: "user",
    id: item.id,
    text: message.text,
    quote: message.reply_to_message ?? null,
    reaction: message.reaction ?? null,
    pinned: message.pinned ?? false,
    at: item.at,
    files: message.files ?? [],
    wake: message.todo_run_wake ?? null,
    workflow: message.selected_workflow ?? null,
  };
}

function replyRow(item: ReplyItem, draft: StreamDraft | null): ChatListRow {
  const streamed = draft?.content;
  const streaming = item.outcome === null;
  return {
    type: "ai",
    id: item.id,
    bubbles: streamed?.bubbles ?? item.bubbles,
    timeline: streamed?.timeline ?? item.timeline,
    followUps: streamed?.follow_up_actions ?? item.follow_up_actions ?? [],
    streaming,
    stopped: item.outcome === REPLY_OUTCOME.STOPPED,
    failureLine:
      item.outcome === REPLY_OUTCOME.FAILED
        ? (item.failure_line ?? null)
        : null,
    canRetry: !streaming && item.retry_target !== null,
    imageUrl: item.image?.url ?? null,
    quote: item.quote ?? null,
    at: item.at,
    isWork: false,
  };
}

function workRow(item: WorkItem, draft: StreamDraft | null): ChatListRow {
  const base = draft?.content.timeline ?? item.timeline;
  const handoffCards = (item.handoff
    ? [{ key: "handoff", card: item.handoff }]
    : []) as unknown as TimelineCard[];
  const streaming = LIVE_WORK_STATUS.has(
    item.status as (typeof WORK_STATUS)[keyof typeof WORK_STATUS],
  );
  return {
    type: "ai",
    id: item.id,
    bubbles: [],
    timeline: {
      steps: [...base.steps],
      cards: [...handoffCards, ...base.cards],
      progress: base.progress,
    },
    followUps: [],
    streaming,
    stopped: STOPPED_WORK.has(item.status),
    failureLine: item.status === "failed" ? "This task failed." : null,
    canRetry: !streaming && item.retry_target !== null,
    imageUrl: item.image?.url ?? null,
    quote: null,
    at: item.at,
    isWork: true,
  };
}

function noticeRow(item: NoticeItem): ChatListRow {
  return {
    type: "ai",
    id: item.id,
    bubbles: item.bubbles,
    timeline: item.timeline,
    followUps: item.follow_up_actions ?? [],
    streaming: false,
    stopped: false,
    failureLine: null,
    canRetry: false,
    imageUrl: null,
    quote: null,
    at: item.at,
    isWork: false,
  };
}

function itemRow(
  item: ScreenItem,
  draft: StreamDraft | null,
): ChatListRow | null {
  switch (item.kind) {
    case SCREEN_ITEM_KIND.USER:
      return userRow(item);
    case SCREEN_ITEM_KIND.REPLY:
      return replyRow(item, draft);
    case SCREEN_ITEM_KIND.WORK:
      return workRow(item, draft);
    case SCREEN_ITEM_KIND.NOTICE:
      return noticeRow(item);
    case SCREEN_ITEM_KIND.WORKFLOW_FIRED:
      return {
        type: "system",
        id: item.id,
        label: `Workflow · ${item.workflow.title}`,
        at: item.at,
      };
    case SCREEN_ITEM_KIND.TODO_WOKE:
      return {
        type: "system",
        id: item.id,
        label: describeTodoRunWake(item.wake),
        at: item.at,
      };
    default:
      return null;
  }
}

function rowFromScreenRow(
  row: ScreenRow,
  sends: Readonly<Record<string, MobileSend>>,
  now: Date,
): ChatListRow | null {
  if (row.kind === "pending") return pendingRow(row.send, sends, now);
  if (row.kind === "draft") return draftRow(row.draft, now);
  return itemRow(row.item, row.draft);
}

/** The chat list's rows: day separators, server items, drafts, pending sends. */
export function composeChatRows(
  view: ConversationView,
  sends: Readonly<Record<string, MobileSend>>,
  now: Date = new Date(),
): ChatListRow[] {
  const raw: ChatListRow[] = [];
  for (const screenRow of screenRows(view)) {
    const row = rowFromScreenRow(screenRow, sends, now);
    if (row) raw.push(row);
  }

  const withDays: ChatListRow[] = [];
  let lastKey: string | null = null;
  for (const row of raw) {
    if (row.type !== "loading" && row.type !== "day") {
      const timestamp = new Date(row.at);
      if (!Number.isNaN(timestamp.getTime())) {
        const key = dayKey(timestamp);
        if (key !== lastKey) {
          lastKey = key;
          withDays.push({
            type: "day",
            id: `day-${key}`,
            label: dayLabel(timestamp, now),
          });
        }
      }
    }
    withDays.push(row);
  }

  const days = withDays.filter((row) => row.type === "day");
  if (
    days.length === 1 &&
    days[0]?.type === "day" &&
    days[0].label === "Today"
  ) {
    return withDays.filter((row) => row.type !== "day");
  }
  return withDays;
}

/** Place the live status line on the streaming row, or as a row of its own. */
export function withLoadingStatus(
  rows: ChatListRow[],
  statusText: string | null,
): ChatListRow[] {
  if (!statusText) return rows;
  const last = rows.at(-1);
  if (last?.type === "ai" && last.streaming) {
    return [...rows.slice(0, -1), { ...last, statusText }];
  }
  return [...rows, { type: "loading", id: "loading-row", text: statusText }];
}
