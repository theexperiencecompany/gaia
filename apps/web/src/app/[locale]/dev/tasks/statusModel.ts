import { appName } from "../marketplace/appModel";
import { type Need, needOf, type Task, type TaskAsk } from "./taskModel";
import { watchStatus } from "./watchModel";
import { checkDay } from "./whenModel";

const capitalised = (text: string) =>
  text.charAt(0).toUpperCase() + text.slice(1);
const uncapitalised = (text: string) =>
  text.charAt(0).toLowerCase() + text.slice(1);

/** Where a task stands right now, in one short line. */
export interface Now {
  kind: "working" | "waiting" | "checking" | "watching" | "paused";
  text: string;
  /** The day GAIA looks at it again by itself. */
  next?: string;
}

/** Why GAIA paused it, where nothing else in the panel says so. */
const PAUSED: Partial<Record<NonNullable<Task["pauseReason"]>, string>> = {
  trigger_retired: "Its trigger no longer exists",
  user_dormant: "Paused while you were away",
  subscription_lapsed: "Paused until you renew",
};

/** The one line about now; nothing when an ask, a banner or the runs already say it. */
export function nowOf(task: Task): Now | undefined {
  const paused = task.pauseReason && PAUSED[task.pauseReason];
  if (paused) return { kind: "paused", text: paused };
  if (task.state === "paused" || task.state === "done" || task.ask)
    return undefined;
  if (task.isReminder) return undefined;
  if (task.when.watch) {
    const text = task.when.watch.blind ? undefined : watchStatus(task);
    return text ? { kind: "watching", text } : undefined;
  }
  if (task.state === "running")
    return { kind: "working", text: task.status ?? "Working on it" };
  if (task.state !== "waiting") return undefined;
  const next = task.nextCheck
    ? capitalised(checkDay(task.nextCheck))
    : undefined;
  switch (task.waitingOn) {
    case "event":
      return {
        kind: "waiting",
        text: `Waiting for ${uncapitalised(task.waitingFor ?? "something new")}`,
        next,
      };
    case "sub_todos":
      return { kind: "waiting", text: "Waiting for its subtasks", next };
    case "unplanned":
      return { kind: "checking", text: "Not planned yet", next };
    default:
      return next
        ? { kind: "checking", text: "Checks again", next }
        : undefined;
  }
}

const NEEDS: Record<Exclude<Need, "reconnect" | "connect">, string> = {
  approval: "Needs approval",
  question: "Has a question",
  blind: "Can't check it",
};

/** What a task needs from you, in two or three words; a missing app is named. */
export function needLabel(task: Task): string | undefined {
  const need = needOf(task);
  if (need !== "reconnect" && need !== "connect") return need && NEEDS[need];
  const [app] = task.disconnected ?? [];
  const verb = need === "reconnect" ? "Reconnect" : "Connect";
  return app ? `${verb} ${appName(app)}` : `${verb} an app`;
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
