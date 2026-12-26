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
