import type { AskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

export interface AskButton {
  label: string;
  onPress: () => void;
}

/** Nothing on its card can put it right: a page GAIA can't see, a start that is gone, an app nobody named. */
export const isFixedInSettings = ({ ask }: AskingTask) =>
  ask.kind === "blind" ||
  ask.kind === "broken_link" ||
  ((ask.kind === "connect" || ask.kind === "reconnect") && !ask.connects);

/** The one thing an ask wants from you; unset when it is answered in words or by picking. */
export function mainButton(
  task: AskingTask,
  answer: AskAnswer,
  /** What it says in your own words, while you are changing it. */
  words: string | undefined,
  /** Opens the task's settings, where some things are put right. */
  onFix: () => void,
): AskButton | undefined {
  const { ask } = task;
  if (isFixedInSettings(task)) return { label: "Fix it", onPress: onFix };
  switch (ask.kind) {
    case "draft":
      return {
        label: `Send to ${ask.draft?.call_name ?? "them"}`,
        onPress: () => void answer.send(words),
      };
    case "approval":
      if (answer.ticks.ticked.length === 0) return undefined;
      return {
        label: decideLabel("Yes", task, answer),
        onPress: () => void answer.decide("approve", words),
      };
    case "read":
      return { label: "Mark as read", onPress: () => void answer.markRead() };
    case "connect":
    case "reconnect":
      return {
        label: ask.kind === "connect" ? "Connect" : "Sign in",
        onPress: answer.signIn,
      };
    default:
      return undefined;
  }
}

/** "Yes" to one thing, "Yes to all 10", "Yes to 8" once two are unticked. */
const decideLabel = (
  word: "Yes" | "No",
  { ask: { actions } }: AskingTask,
  { ticks: { ticked } }: AskAnswer,
) => {
  if (actions.length < 2) return word;
  return ticked.length === actions.length
    ? `${word} to all ${actions.length}`
    : `${word} to ${ticked.length}`;
};

/** The no beside that yes; unset when there is nothing to refuse. */
export function denyButton(
  task: AskingTask,
  answer: AskAnswer,
): AskButton | undefined {
  if (task.ask.kind !== "approval" || answer.ticks.ticked.length === 0)
    return undefined;
  return {
    label: decideLabel("No", task, answer),
    onPress: () => void answer.decide("deny"),
  };
}

/** Whether an ask can wait for tomorrow: a yes or no to a call GAIA is stopped at cannot. */
export const canWait = ({ ask }: AskingTask) =>
  ask.kind === "draft" || (ask.kind === "question" && ask.happened !== null);
