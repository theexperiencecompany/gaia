import type { Task, TaskAsk } from "./taskModel";
import { watchStatus } from "./watchModel";
import { checkDay } from "./whenModel";

/** GAIA's latest line on a one-off task; what it waits for has its own row. */
export function statusLine(task: Task): string | undefined {
  // A watch stands where its latest reading is; one that can't see says so in its ask.
  if (task.when.watch)
    return task.when.watch.blind ? undefined : watchStatus(task);
  return task.status;
}

const capitalised = (text: string) =>
  text.charAt(0).toUpperCase() + text.slice(1);

/** GAIA's own plan for a waiting task: what would wake it, and when it looks anyway. */
export interface Waiting {
  label: "Waiting for" | "Next check";
  value: string;
  /** The backup look, under what it waits for. */
  check?: string;
}

export function waitingOf(task: Task): Waiting | undefined {
  if (task.state !== "waiting" || task.when.watch) return undefined;
  const next = task.nextCheck ? checkDay(task.nextCheck) : undefined;
  const check = next && `Checks again ${next}`;
  switch (task.waitingOn) {
    case "event":
      return {
        label: "Waiting for",
        value: task.waitingFor ?? "Something new",
        check,
      };
    case "sub_todos":
      return { label: "Waiting for", value: "Its subtasks", check };
    case "user":
      // The ask itself says this.
      return undefined;
    case "unplanned":
      return next
        ? { label: "Next check", value: `${capitalised(next)}, to plan it` }
        : undefined;
    default:
      return next
        ? { label: "Next check", value: capitalised(next) }
        : undefined;
  }
}

/** What happens to an unanswered question (if_no_reply), by when it expires. */
export function noReplyLine(
  plan: NonNullable<TaskAsk["ifNoReply"]>,
  expires?: string,
): string {
  if (plan.plan === "hold") return "GAIA waits until you answer.";
  const by = expires ? `No reply by ${checkDay(expires)}` : "No reply";
  if (plan.plan === "ask_again") return `${by} and GAIA asks once more.`;
  return `${by} and GAIA ${plan.defaultAction ?? "goes ahead"}.`;
}
