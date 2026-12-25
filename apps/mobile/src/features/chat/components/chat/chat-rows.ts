import type {
  FileData,
  NoticeItem,
  Reaction,
  ReplyItem,
  ReplyToMessageData,
  SelectedWorkflowDataOutput,
  TimelineCard,
  TodoRunWake,
  ToolTimeline,
  UserItem,
  WorkItem,
} from "@gaia/shared/api/generated";
import {
  type ConversationView,
  LIVE_WORK_STATUS,
  layOutRows,
  REPLY_OUTCOME,
  SCREEN_ITEM_KIND,
  type ScreenItem,
  type ScreenRow,
  STOPPED_WORK,
  type StreamDraft,
  screenRows,
  type WORK_STATUS,
} from "@gaia/shared/conversation";
import { describeTodoRunWake } from "@gaia/shared/todos";
import { dayName, TODAY } from "@gaia/shared/utils";
import type { MobileSend } from "@/features/chat/chat-stores";
import type { WorkingLine } from "@/features/chat/gaia/WorkingRow";

/** The tool a sent message asked for. */
export interface SentTool {
  name: string;
  category: string | null;
}

export type ChatListRow =
  | { type: "day"; id: string; label: string }
  | { type: "system"; id: string; label: string; at: string }
  | {
      type: "pending";
      withPrev: boolean;
      withNext: boolean;
      id: string;
      text: string;
      files: readonly FileData[];
      tool: SentTool | null;
      failed: boolean;
      at: string;
    }
  | {
      type: "user";
      withPrev: boolean;
      withNext: boolean;
      id: string;
      text: string;
      quote: ReplyToMessageData | null;
      reaction: Reaction | null;
      pinned: boolean;
      at: string;
      files: readonly FileData[];
      tool: SentTool | null;
      wake: TodoRunWake | null;
      workflow: SelectedWorkflowDataOutput | null;
    }
  | {
      type: "ai";
      withPrev: boolean;
      withNext: boolean;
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
      pinned: boolean;
      at: string;
      isWork: boolean;
      /** What GAIA is doing for it now. */
      working?: WorkingLine;
    }
  | { type: "loading"; id: string; working: WorkingLine };

type Ungrouped<Row> = Row extends { withPrev: boolean }
  ? Omit<Row, "withPrev" | "withNext">
  : Row;
/** A row before its place among its neighbours is known. */
type BuiltRow = Ungrouped<
  Extract<ChatListRow, { type: "pending" | "user" | "ai" | "system" }>
>;

function dayLabel(date: Date, now: Date): string {
  const named = dayName(date, now);
  if (named) return named;
  const options: Intl.DateTimeFormatOptions = {
    month: "short",
    day: "numeric",
  };
  if (date.getFullYear() !== now.getFullYear()) options.year = "numeric";
  return date.toLocaleDateString(undefined, options);
}

function sentTool(
  message:
    | { selected_tool?: string | null; tool_category?: string | null }
    | undefined,
): SentTool | null {
  if (!message?.selected_tool) return null;
  return {
    name: message.selected_tool,
    category: message.tool_category ?? null,
  };
}

function pendingRow(
  send: { id: string; text: string },
  sends: Readonly<Record<string, MobileSend>>,
  now: Date,
): BuiltRow {
  const queued = sends[send.id];
  return {
    type: "pending",
    id: send.id,
    text: send.text,
    files: queued?.files ?? [],
    tool: sentTool(queued?.body),
    failed: queued?.failed ?? false,
    at: queued?.sentAt ?? now.toISOString(),
  };
}

function draftRow(draft: StreamDraft, now: Date): BuiltRow {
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
    pinned: false,
    at: now.toISOString(),
    isWork: false,
  };
}

function userRow(item: UserItem): BuiltRow {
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
    tool: sentTool(message),
    wake: message.todo_run_wake ?? null,
    workflow: message.selected_workflow ?? null,
  };
}

function replyRow(item: ReplyItem, draft: StreamDraft | null): BuiltRow {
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
    pinned: item.pinned,
    at: item.at,
    isWork: false,
  };
}

function workRow(item: WorkItem, draft: StreamDraft | null): BuiltRow {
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
    pinned: false,
    at: item.at,
    isWork: true,
  };
}

function noticeRow(item: NoticeItem): BuiltRow {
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
    pinned: false,
    at: item.at,
    isWork: false,
  };
}

function itemRow(item: ScreenItem, draft: StreamDraft | null): BuiltRow | null {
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
): BuiltRow | null {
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
  const laidOut = layOutRows(screenRows(view), { now });
  // A chat that is all from today needs no day named.
  const isAllToday =
    laidOut.filter(({ day }) => day).length === 1 &&
    dayName(laidOut[0].day ?? now, now) === TODAY;
  return laidOut.flatMap(
    ({ row, day, isGroupedWithPrev, isGroupedWithNext }): ChatListRow[] => {
      const shown = rowFromScreenRow(row, sends, now);
      const dayRow: ChatListRow[] =
        day && !isAllToday
          ? [
              {
                type: "day",
                id: `day-${day.toDateString()}`,
                label: dayLabel(day, now),
              },
            ]
          : [];
      if (!shown) return dayRow;
      if (shown.type === "system") return [...dayRow, shown];
      return [
        ...dayRow,
        { ...shown, withPrev: isGroupedWithPrev, withNext: isGroupedWithNext },
      ];
    },
  );
}

/** Place what GAIA is doing on the streaming row, or as a row of its own. */
export function withWorkingLine(
  rows: ChatListRow[],
  working: WorkingLine | null,
): ChatListRow[] {
  if (!working) return rows;
  const last = rows.at(-1);
  if (last?.type === "ai" && last.streaming)
    return [...rows.slice(0, -1), { ...last, working }];
  return [...rows, { type: "loading", id: "loading-row", working }];
}
