import { differenceInCalendarDays, format, isToday, parseISO } from "date-fns";

import type { Priority } from "@/types/features/todoTypes";
import type {
  Task,
  TaskAsk,
  TaskOrigin,
  TaskRun,
  TaskSource,
  TaskState,
  TaskWhen,
  TriggerData,
} from "../taskModel";
import { NO_WHEN, onDate, onEvent, onSchedule } from "../whenModel";
import type {
  MigratedTask,
  SubscriptionResponse,
  TaskResponse,
  TaskRunResponse,
} from "./realTypes";

/** A due date with no time of day is stored as the last minute of its day. */
const END_OF_DAY = "23:59";

const SOURCE_LABEL: Record<
  NonNullable<TaskResponse["external_ref"]>["source"],
  string
> = {
  gmail_thread: "Email thread",
  inbox_desk: "Inbox desk",
};

const HOURLY_RULE = /^every_(\d+)h$/;

const RUN_OUTCOME = {
  success: "success",
  failed: "failed",
  skipped: "skipped",
  running: "running",
} as const;

/** "3m 4s", "18s": the run's duration_seconds as it reads. */
function durationLabel(seconds: number | null): string | undefined {
  if (seconds === null) return undefined;
  const whole = Math.round(seconds);
  const minutes = Math.floor(whole / 60);
  return minutes > 0 ? `${minutes}m ${whole % 60}s` : `${whole}s`;
}

const firstLine = (text: string | null) => text?.split("\n", 1)[0]?.trim();

const RUN_ID_PREFIX = /^run [0-9a-f][0-9a-f-]*:\s*/i;
const SUMMARY_TAIL = /\s*\(summary=(['"])([\s\S]*)\1\)\s*$/;

/** A run's saved summary without the run id or the wrapper it was stored in. */
function cleanSummary(text: string): string {
  const line = text.split("\n", 1)[0].trim().replace(RUN_ID_PREFIX, "");
  const tail = SUMMARY_TAIL.exec(line);
  return (tail ? tail[2] : line).replace(/\s+/g, " ").trim();
}

const LOG_LINE = /^-\s+\S+\s+\[([^\]]+)\]\s*(.*)$/;
const LOG_NOISE = new Set(["scheduled", "run_started", "run_finished"]);

/** The readable part of a run log: its entries, without timestamps and housekeeping. */
function humanLog(text: string | null): string | undefined {
  if (!text) return undefined;
  const kept: string[] = [];
  let matched = false;
  for (const line of text.split("\n")) {
    const entry = LOG_LINE.exec(line.trim());
    if (!entry) continue;
    matched = true;
    if (!LOG_NOISE.has(entry[1]) && entry[2]) kept.push(entry[2]);
  }
  return matched ? kept.join("\n") || undefined : text;
}

/** "Today, 8:00 AM", "Yesterday, 4:30 PM", "Tue, 2:14 PM": when a run started. */
function runAt(iso: string): string {
  const date = parseISO(iso);
  const away = differenceInCalendarDays(date, new Date());
  const day =
    away === 0
      ? "Today"
      : away === -1
        ? "Yesterday"
        : away > -7 && away < 7
          ? format(date, "EEE")
          : format(date, "MMM d");
  return `${day}, ${format(date, "h:mm a")}`;
}

function toRun(run: TaskRunResponse): TaskRun {
  return {
    id: run.run_id,
    at: runAt(run.started_at),
    outcome: run.status ? RUN_OUTCOME[run.status] : "history",
    summary: cleanSummary(
      run.summary ?? firstLine(run.log_text) ?? "No summary kept",
    ),
    duration: durationLabel(run.duration_seconds),
    trigger:
      run.trigger_type === "scheduled_todo" ? "schedule" : run.trigger_type,
    trace: [],
    error: run.error_message ?? undefined,
    log: humanLog(run.log_text),
  };
}

/** The subscription's own settings: its trigger_data without the trigger's name, keeping what the demo can show. */
function triggerDataOf(
  subscription: SubscriptionResponse,
): TriggerData | undefined {
  const entries = Object.entries(subscription.trigger_data ?? {}).filter(
    (entry): entry is [string, TriggerData[string]] =>
      entry[0] !== "trigger_name" &&
      (typeof entry[1] === "string" ||
        typeof entry[1] === "number" ||
        typeof entry[1] === "boolean" ||
        (Array.isArray(entry[1]) &&
          entry[1].every((item) => typeof item === "string"))),
  );
  return entries.length > 0 ? Object.fromEntries(entries) : undefined;
}

function repeatWhen(
  rule: string,
  timezone: string | null | undefined,
  nextRun: string | undefined,
): TaskWhen {
  const hours = HOURLY_RULE.exec(rule)?.[1];
  const base: TaskWhen =
    hours !== undefined
      ? {
          kind: "schedule",
          cron: rule,
          label: Number(hours) === 1 ? "Every hour" : `Every ${hours} hours`,
        }
      : rule === "daily"
        ? { kind: "schedule", cron: rule, label: "Every day" }
        : onSchedule(rule, timezone ?? undefined);
  return {
    ...base,
    timezone: timezone ?? undefined,
    order: nextRun
      ? differenceInCalendarDays(parseISO(nextRun), new Date())
      : base.order,
  };
}

function eventWhen(task: TaskResponse): TaskWhen {
  const [subscription] = task.subscriptions;
  if (!subscription) return { kind: "event", label: "Event" };
  const gate = subscription.gate?.enabled ? subscription.gate : null;
  return onEvent(
    subscription.trigger_name,
    gate?.display_condition,
    triggerDataOf(subscription),
  );
}

function whenOf(task: TaskResponse): TaskWhen {
  switch (task.when.kind) {
    case "none":
      return NO_WHEN;
    case "date": {
      const at = parseISO(task.when.at);
      const time = format(at, "HH:mm");
      return onDate(at, time === END_OF_DAY ? undefined : time);
    }
    case "event":
      return eventWhen(task);
    case "repeat":
      return repeatWhen(task.when.rule, task.when.timezone, task.when.next_run);
  }
}

function askOf(task: TaskResponse): TaskAsk | undefined {
  const question = task.waiting?.question;
  if (!question) return undefined;
  return {
    kind: "question",
    prompt: question.text,
    ifNoReply: {
      plan: question.if_no_reply,
      defaultAction: question.default_action ?? undefined,
    },
  };
}

function stateOf(task: TaskResponse, when: TaskWhen): TaskState {
  if (task.completed) return "done";
  if (task.assignee === "user") return "open";
  if (!task.active) return "paused";
  if (when.kind === "schedule" || when.kind === "event") return "standing";
  if (task.waiting) return "waiting";
  if (task.run_state === "running") return "running";
  return when.kind === "at" ? "scheduled" : "open";
}

function pauseReasonOf(task: TaskResponse): Task["pauseReason"] {
  if (task.pause_reason === "trigger_retired") return "trigger_retired";
  return task.blocked_on_integrations.length > 0
    ? "integration_missing"
    : undefined;
}

function sourceOf(task: TaskResponse): TaskSource | undefined {
  // Only an email thread is somewhere you can go back to; the desk itself is not.
  if (task.external_ref?.source !== "gmail_thread") return undefined;
  return { app: "gmail", label: SOURCE_LABEL[task.external_ref.source] };
}

/** A system task's key, "gmail:inbox_desk" or "daily_briefing", as the sentence for why it exists. */
function originOf(task: TaskResponse): TaskOrigin | undefined {
  if (!task.system_key && !task.source_integration) return undefined;
  const [prefix, name] = (task.system_key ?? "").split(":");
  const key = (name ?? prefix).replaceAll("_", " ");
  return {
    app: task.source_integration ?? (name ? prefix : undefined),
    why: key ? `${key[0].toUpperCase()}${key.slice(1)}` : "Set up by GAIA",
  };
}

function iconOf(task: TaskResponse): Task["icon"] {
  return task.icon && task.icon_color
    ? { name: task.icon, color: task.icon_color }
    : undefined;
}

/**
 * One migrated task as the Tasks UI models it. A to-do's body is its description;
 * a GAIA task's body is what GAIA should do. Its status line is its newest run's summary.
 */
export function toTask({ task, runs }: MigratedTask): Task {
  const when = whenOf(task);
  const isGaia = task.assignee === "gaia";
  const taskRuns = runs.runs.map(toRun);
  const latest = taskRuns.find((run) => run.outcome !== "history");
  return {
    id: task.id,
    title: task.title,
    description: isGaia || !task.body ? undefined : task.body,
    instructions: isGaia && task.body ? task.body : undefined,
    assignee: isGaia ? "gaia" : "you",
    state: stateOf(task, when),
    when,
    status: isGaia ? latest?.summary : undefined,
    waitingOn: isGaia ? task.waiting?.on : undefined,
    nextCheck: task.next_check_at ?? undefined,
    ask: askOf(task),
    integrations: task.integration_ids,
    disconnected:
      task.missing_integrations.length > 0
        ? task.missing_integrations
        : undefined,
    pauseReason: pauseReasonOf(task),
    source: sourceOf(task),
    origin: originOf(task),
    priority: task.priority as Priority,
    statusFlags: task.status_flags.length > 0 ? task.status_flags : undefined,
    parentId: task.parent_id ?? undefined,
    icon: iconOf(task),
    checklist: [],
    runs: taskRuns,
    runCount: task.total_runs,
    delivery: task.delivery,
    doneToday: task.completed_at ? isToday(parseISO(task.completed_at)) : false,
  };
}
