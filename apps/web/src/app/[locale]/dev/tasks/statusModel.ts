import { appName } from "../marketplace/appModel";
import { type Need, needOf, type Task, type TaskAsk } from "./taskModel";
import { ago } from "./watchModel";
import { checkDay } from "./whenModel";

const uncapitalised = (text: string) =>
  text.charAt(0).toLowerCase() + text.slice(1);

/** Where a task stands right now: what is happening, and when GAIA looks next. */
export interface Now {
  text: string;
  detail?: string;
  isPaused?: boolean;
}

/** Why GAIA paused it, where nothing else in the panel says so. */
const PAUSED: Partial<Record<NonNullable<Task["pauseReason"]>, string>> = {
  trigger_retired: "Its trigger no longer exists",
  user_dormant: "Paused while you were away",
  subscription_lapsed: "Paused until you renew",
};

/** Says what the icon beside it means; nothing when a card or a banner below already does. */
export function nowOf(task: Task): Now | undefined {
  const paused = task.pauseReason && PAUSED[task.pauseReason];
  if (paused) return { text: paused, isPaused: true };
  if (task.state === "paused" || task.state === "done") return undefined;
  if (task.ask) return { text: "Waiting for you" };
  if (needOf(task)) return undefined;
  if (task.when.watch) {
    const { reading } = task.when.watch;
    return reading
      ? { text: reading.value, detail: `Checked ${ago(reading.at)}` }
      : { text: "Watching" };
  }
  if (task.state === "running") return { text: task.status ?? "Working on it" };
  if (task.state === "scheduled") return { text: "Not started yet" };
  if (task.state !== "waiting") return undefined;
  const detail = task.nextCheck && `Checks again ${checkDay(task.nextCheck)}`;
  switch (task.waitingOn) {
    case "event":
      return {
        text: task.waitingFor
          ? `Waiting for ${uncapitalised(task.waitingFor)}`
          : (task.status ?? "Waiting"),
        detail,
      };
    case "sub_todos":
      return { text: "Waiting for its subtasks", detail };
    case "unplanned":
      return { text: "Not planned yet", detail };
    default:
      return { text: "Waiting", detail };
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
