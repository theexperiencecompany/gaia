import type { TimelineStep, ToolTimeline } from "../../api/generated";
import type { ToolCallEntry } from "../../chat";
import type { ConversationView } from "../../conversation";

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

/** Whether the answer is on its way in: GAIA has started to write, and no tool runs beside it. */
export function isAnswering({ drafts }: ConversationView): boolean {
  const draft = drafts.at(-1);
  if (!draft) return false;
  const { bubbles, timeline } = draft.content;
  return bubbles.some((bubble) => bubble.trim()) && !isStepRunning(timeline);
}
