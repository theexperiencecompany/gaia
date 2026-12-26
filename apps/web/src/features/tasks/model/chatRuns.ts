import type { ApprovalRequestData, ToolCallEntry } from "@shared/chat";
import {
  SCREEN_ITEM_KIND,
  type ScreenItem,
  timelineShows,
} from "@shared/conversation";

import type { ChatItem } from "@/features/tasks/model/chatAsks.types";
import { approvalsIn } from "@/features/tasks/model/chatCards";

/** What the server files a task's messages in its chat under, before the id of their run or their task. */
export const NOTICE = { asked: "asked:", news: "task_message:" };

/** Everything in a task's chat from one start of GAIA's work to the next. */
export interface ChatRun {
  items: ScreenItem[];
  /** What started the one after it. */
  next?: ChatItem<"todo_woke">;
}

export function runsOf(items: readonly ScreenItem[]): ChatRun[] {
  const runs: ChatRun[] = [{ items: [] }];
  for (const item of items) {
    const run = runs[runs.length - 1];
    if (item.kind !== SCREEN_ITEM_KIND.TODO_WOKE) run.items.push(item);
    else {
      run.next = item;
      runs.push({ items: [] });
    }
  }
  return runs;
}

export const noticeIn = ({ items }: ChatRun, under: string) =>
  items.findLast(
    (item): item is ChatItem<"notice"> =>
      item.kind === SCREEN_ITEM_KIND.NOTICE && item.id.startsWith(under),
  );

/** The result a run told you, as GAIA's own message. */
export const resultIn = ({ items }: ChatRun) =>
  items.findLast(
    (item) => item.kind === SCREEN_ITEM_KIND.REPLY && item.narrates.length > 0,
  );

/** Work that stopped for your yes or no, and what GAIA wrote about it. */
export interface StoppedWork {
  run: ChatRun;
  work: ChatItem<"work">;
  approvals: ApprovalRequestData[];
  reports: ChatItem<"reply">[];
}

/** What GAIA wrote of that work by itself; its answer to a message of yours is a message of its own. */
function reportsOf(
  work: ChatItem<"work">,
  { items }: ChatRun,
): ChatItem<"reply">[] {
  const since = items.slice(items.indexOf(work) + 1);
  const said = since.findIndex(({ kind }) => kind === SCREEN_ITEM_KIND.USER);
  return (said === -1 ? since : since.slice(0, said)).filter(
    (item): item is ChatItem<"reply"> =>
      item.kind === SCREEN_ITEM_KIND.REPLY &&
      item.narrates.includes(work.task_id) &&
      item.image === null &&
      !timelineShows(item.timeline),
  );
}

export const stoppedIn = (runs: ChatRun[]): StoppedWork[] =>
  runs.flatMap((run) =>
    run.items.flatMap((work) => {
      if (work.kind !== SCREEN_ITEM_KIND.WORK) return [];
      const approvals = approvalsIn(work.timeline);
      if (approvals.length === 0) return [];
      return [{ run, work, approvals, reports: reportsOf(work, run) }];
    }),
  );

/** Whether GAIA started this work on words of yours that answered the question before it. */
export function isAnswer(item: ScreenItem): boolean {
  if (item.kind !== SCREEN_ITEM_KIND.WORK || !item.handoff) return false;
  const call = item.handoff.data as ToolCallEntry;
  return "inputs" in call && Boolean(call.inputs?.answer_words);
}

/** When the chat last heard GAIA ask something, by its log. */
export function lastAskedAt(items: readonly ScreenItem[]): string | undefined {
  const asked = items.flatMap((item) => {
    if (item.kind === SCREEN_ITEM_KIND.WORK)
      return approvalsIn(item.timeline).flatMap(
        ({ asked_at }) => asked_at ?? [],
      );
    return item.id.startsWith(NOTICE.asked) ? item.at : [];
  });
  return asked.toSorted((a, b) => Date.parse(a) - Date.parse(b)).at(-1);
}
