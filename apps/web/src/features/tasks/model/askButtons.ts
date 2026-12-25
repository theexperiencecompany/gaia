import type { AskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

export interface AskButton {
  label: string;
  onPress: () => void;
}

/** The one thing an ask wants from you; unset when it is answered in words or by picking. */
export function mainButton(
  task: AskingTask,
  answer: AskAnswer,
  /** The mail in your own words, while you are changing it. */
  words?: string,
): AskButton | undefined {
  const { ask } = task;
  switch (ask.kind) {
    case "draft":
      return {
        label: `Send to ${ask.draft?.call_name ?? "them"}`,
        onPress: () => void answer.send(words),
      };
    case "approval":
      return { label: "Yes", onPress: () => void answer.decide("approve") };
    case "connect":
    case "reconnect":
      if (!ask.connects) return undefined;
      return {
        label: ask.kind === "connect" ? "Connect" : "Sign in",
        onPress: answer.signIn,
      };
    default:
      return undefined;
  }
}

/** Whether an ask can wait for tomorrow: a yes or no to a call GAIA is stopped at cannot. */
export const canWait = ({ ask }: AskingTask) =>
  ask.kind === "draft" || (ask.kind === "question" && ask.happened !== null);
