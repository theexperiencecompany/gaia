import type { TimelineCard, ToolTimeline } from "@shared/api/generated";
import {
  APPROVAL_REQUEST_TOOL_NAME,
  type ApprovalRequestData,
} from "@shared/chat";
import {
  cardData,
  LIVE_WORK_STATUS,
  type ScreenItem,
} from "@shared/conversation";

/** What work in a chat stopped at for a yes or no, as it stands now. */
export const approvalsIn = (timeline: ToolTimeline) =>
  cardData(timeline, APPROVAL_REQUEST_TOOL_NAME) as ApprovalRequestData[];

/**
 * The cards of a task's work that stand beside what it asks: not its approvals, nor the drafts a yes
 * sends. While it still works, any draft may be one it is about to ask for.
 */
export function cardsBeside({
  timeline,
  status,
}: Extract<ScreenItem, { kind: "work" }>): TimelineCard[] {
  const isWorking = LIVE_WORK_STATUS.has(status);
  const drafts = approvalsIn(timeline).flatMap(
    ({ args_preview }) => args_preview.draft_id ?? [],
  );
  const isAsked = (url: string | null) =>
    isWorking || drafts.some((draft) => url?.endsWith(`/${draft}`));
  return timeline.cards.flatMap(({ key, card }): TimelineCard[] => {
    if (card.tool_name === APPROVAL_REQUEST_TOOL_NAME) return [];
    if (card.tool_name !== "email_compose_data") return [{ key, card }];
    const data = card.data
      .map((mails) => mails.filter(({ open_url }) => !isAsked(open_url)))
      .filter((mails) => mails.length > 0);
    return data.length > 0 ? [{ key, card: { ...card, data } }] : [];
  });
}

/**
 * The cards of one answer with each task on the last card that has it, as it stands after everything
 * done to it. A list GAIA only looked up to change one of its tasks is not shown at all.
 */
export function eachTaskOnce(cards: readonly TimelineCard[]): TimelineCard[] {
  const shown = new Set<string>();
  return cards
    .toReversed()
    .flatMap(({ key, card }): TimelineCard[] => {
      if (card.tool_name !== "task_data") return [{ key, card }];
      const tasks = card.data.tasks.filter(({ id }) => !shown.has(id));
      const isAsItWas = tasks.length === card.data.tasks.length;
      if (tasks.length === 0 || (card.data.action === "listed" && !isAsItWas))
        return [];
      for (const { id } of tasks) shown.add(id);
      const data = isAsItWas ? card.data : { ...card.data, tasks };
      return [{ key, card: { ...card, data } }];
    })
    .toReversed();
}
