import type { TimelineStep, ToolTimeline } from "../../api/generated";
import type { ToolCallEntry } from "../../chat";
import { DISPLAY_STATE, SCREEN_ITEM_KIND } from "../../conversation/kinds";
import type { LoadingRow } from "../../conversation/selectors";
import type { ConversationView } from "../../conversation/types";

function isRunning({ kind, data }: TimelineStep): boolean {
  if (kind !== "tool") return false;
  const call = data as unknown as ToolCallEntry;
  if ("reasoning" in call) return false;
  return call.output == null && !call.failed;
}

/** Whether the newest call is still under way. */
export function isStepRunning({ steps }: ToolTimeline): boolean {
  const newest = steps.at(-1);
  return newest !== undefined && isRunning(newest);
}

/** The timeline without the call still under way, for a screen that shows that one by itself. */
export const finishedPart = (timeline: ToolTimeline): ToolTimeline =>
  isStepRunning(timeline)
    ? { ...timeline, steps: timeline.steps.slice(0, -1) }
    : timeline;

/** Whether the answer is on its way in, or already in with the server still to say the turn is over: GAIA has started to write, and no tool runs beside it. */
export function isAnswering(view: ConversationView): boolean {
  const draft = view.drafts.at(-1);
  if (!draft) {
    const last = view.items.at(-1);
    return (
      view.display === DISPLAY_STATE.THINKING &&
      view.pending.length === 0 &&
      last?.kind === SCREEN_ITEM_KIND.REPLY &&
      last.outcome !== null
    );
  }
  const { bubbles, timeline } = draft.content;
  return bubbles.some((bubble) => bubble.trim()) && !isStepRunning(timeline);
}

/** The loading row without a call that is over already: the server names the last one until the next begins. */
export function withoutFinishedCall(
  row: LoadingRow,
  { drafts }: ConversationView,
): LoadingRow {
  const timeline = drafts.at(-1)?.content.timeline;
  const isOver =
    timeline?.steps.at(-1)?.kind === "tool" && !isStepRunning(timeline);
  return isOver ? { ...row, progress: null } : row;
}
