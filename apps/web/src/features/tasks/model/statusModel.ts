import { parseISO } from "date-fns";
import { atMoment } from "@/features/tasks/model/momentWords";
import { isRepeating, missingApps } from "@/features/tasks/model/taskModel";
import type {
  Need,
  PauseReason,
  Task,
  WhenKind,
} from "@/features/tasks/model/taskModel.types";
import { ago } from "@/features/tasks/model/watchModel";
import { checkDay } from "@/features/tasks/model/whenModel";

/** Words that begin with a capital only where they begin a line: "Every day", not "Dana" or "Jan 6". */
const OPENER =
  /^(?:Every|Weekdays|Weekends|Today|Tomorrow|The|An?|Your|Their|Someone)\b/;

/** A phrase as it reads inside a sentence. */
const uncapitalised = (text: string) =>
  text.replace(OPENER, (word) => word.toLowerCase());

/** Where a task stands right now: what is happening, and when GAIA looks next. */
export interface Now {
  text: string;
  detail?: string;
  isPaused?: boolean;
}

/** Why GAIA paused it, where nothing else on its page says so. */
const PAUSED: Partial<Record<PauseReason, string>> = {
  trigger_retired: "Its trigger no longer exists",
  invalid_schedule: "Its schedule needs fixing",
  user_dormant: "Paused while you were away",
  subscription_lapsed: "Paused until you renew",
};

const again = (at: string) => `you again ${atMoment(parseISO(at))}`;
const asksAgain = (at: string) => `Asks ${again(at)}`;

/** Says what the icon beside it means; nothing when a card or a banner below already does. */
function nowOf(task: Task): Now | undefined {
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
  if (task.asksAgainAt) return { text: asksAgain(task.asksAgainAt) };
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
  undelivered: "Not delivered",
};

/** What a task needs from you, in two or three words; a missing app is named. */
export function needLabel(task: Task): string | undefined {
  const { need } = task;
  if (need !== "reconnect" && need !== "connect") return need && NEEDS[need];
  const [app] = missingApps(task);
  const verb = need === "reconnect" ? "Reconnect" : "Connect";
  return app ? `${verb} ${app.name}` : `${verb} an app`;
}

/** What a task that is switched off is called: a repeat is paused, a one-off stopped. */
export const offLabel = (task: Pick<Task, "when">) =>
  isRepeating(task.when) ? "Paused" : "Stopped";

const STARTS: Record<WhenKind, string> = {
  anytime: "Runs when you ask",
  at: "Scheduled",
  schedule: "Repeats",
  event: "Runs when something happens",
  watch: "Watching",
  follow: "Runs after another task",
};

/** Where GAIA's task stands, read after its name on the task's page: "GAIA is working on it". */
export function standingOf(task: Task): Now {
  const { when, state, nextRun } = task;
  if (state === "done") return { text: "finished this" };
  if (state === "paused")
    return {
      text: "waits until you resume this",
      detail: nowOf(task)?.text,
    };
  if (state === "running") return { text: "is working on it" };
  if (task.asksAgainAt) return { text: `asks ${again(task.asksAgainAt)}` };
  if (when.watch) {
    const { reading } = when.watch;
    return reading
      ? {
          text: `last saw ${reading.value}`,
          detail: `checked ${ago(reading.at)}`,
        }
      : { text: "is watching for it" };
  }
  if (state === "waiting") {
    const { waitingFor, nextCheck } = task;
    return {
      text: waitingFor
        ? `is waiting for ${uncapitalised(waitingFor)}`
        : "is waiting",
      detail: nextCheck && `looks again ${checkDay(nextCheck)}`,
    };
  }
  if (when.kind === "event") return { text: "starts when it happens" };
  if (isRepeating(when) && nextRun)
    return { text: `works on this again ${checkDay(nextRun)}` };
  if (when.label) return { text: `starts ${uncapitalised(when.label)}` };
  return { text: "starts when you ask" };
}

/** What GAIA is doing with a task, for its row; nothing where the time or the reading beside it says so. */
export function doingLabel(task: Task): string | undefined {
  if (task.assignee !== "gaia" || task.state === "paused") return undefined;
  if (task.asksAgainAt) return asksAgain(task.asksAgainAt);
  if (task.state === "running") return "Working on it";
  if (task.when.label) return undefined;
  return task.state === "waiting" ? nowOf(task)?.text : STARTS.anytime;
}

/** What a GAIA task is doing, or how it starts, in words, for its tile to say on hover. */
export function glyphLabel(task: Task): string {
  if (task.state === "paused") return offLabel(task);
  if (task.state === "running") return "Working on it";
  if (task.state === "scheduled") return "Scheduled";
  if (task.state === "waiting" && !task.when.watch) return "Waiting";
  return STARTS[task.when.kind];
}
