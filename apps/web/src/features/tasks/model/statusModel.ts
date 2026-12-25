import { isRepeating, missingApps } from "@/features/tasks/model/taskModel";
import type {
  Need,
  PauseReason,
  Task,
  WhenKind,
} from "@/features/tasks/model/taskModel.types";
import { ago } from "@/features/tasks/model/watchModel";
import { checkDay } from "@/features/tasks/model/whenModel";

const uncapitalised = (text: string) =>
  text.charAt(0).toLowerCase() + text.slice(1);

/** Where a task stands right now: what is happening, and when GAIA looks next. */
export interface Now {
  text: string;
  detail?: string;
  isPaused?: boolean;
}

/** Why GAIA paused it, where nothing else in the panel says so. */
const PAUSED: Partial<Record<PauseReason, string>> = {
  trigger_retired: "Its trigger no longer exists",
  invalid_schedule: "Its schedule needs fixing",
  user_dormant: "Paused while you were away",
  subscription_lapsed: "Paused until you renew",
};

/** Says what the icon beside it means; nothing when a card or a banner below already does. */
export function nowOf(task: Task): Now | undefined {
  const paused = task.pauseReason && PAUSED[task.pauseReason];
  if (paused) return { text: paused, isPaused: true };
  if (task.state === "paused" || task.state === "done") return undefined;
  if (task.ask && task.ask.group !== "fix") return { text: "Waiting for you" };
  if (task.need) return undefined;
  if (task.when.watch) {
    const { reading } = task.when.watch;
    return reading
      ? { text: reading.value, detail: `Checked ${ago(reading.at)}` }
      : { text: "Watching" };
  }
  if (task.state === "running") return { text: "Working on it" };
  if (task.state === "scheduled") return { text: "Not started yet" };
  if (task.state !== "waiting") return undefined;
  return {
    text: task.waitingFor
      ? `Waiting for ${uncapitalised(task.waitingFor)}`
      : "Waiting",
    detail: task.nextCheck && `Checks again ${checkDay(task.nextCheck)}`,
  };
}

const NEEDS: Record<Exclude<Need, "reconnect" | "connect">, string> = {
  approval: "Needs approval",
  question: "Has a question",
  draft: "Ready to send",
  read: "Ready to read",
  blind: "Can't check it",
  broken_link: "Nothing starts it",
};

/** What a task needs from you, in two or three words; a missing app is named. */
export function needLabel(task: Task): string | undefined {
  const { need } = task;
  if (need !== "reconnect" && need !== "connect") return need && NEEDS[need];
  const [app] = missingApps(task);
  const verb = need === "reconnect" ? "Reconnect" : "Connect";
  return app ? `${verb} ${app.name}` : `${verb} an app`;
}

/** What a task that is switched off is called: a repeat is disabled, a one-off stopped. */
export const offLabel = (task: Pick<Task, "when">) =>
  isRepeating(task.when) ? "Disabled" : "Stopped";

const STARTS: Record<WhenKind, string> = {
  anytime: "Runs when you ask",
  at: "Scheduled",
  schedule: "Repeats",
  event: "Runs when something happens",
  watch: "Watching",
  follow: "Runs after another task",
};

/** What a GAIA task is doing, or how it starts, in words, for the panel's tile to say on hover. */
export function glyphLabel(task: Task): string {
  if (task.state === "paused") return offLabel(task);
  if (task.state === "running") return "Working on it";
  if (task.state === "scheduled") return "Scheduled";
  if (task.state === "waiting" && !task.when.watch) return "Waiting";
  return STARTS[task.when.kind];
}
