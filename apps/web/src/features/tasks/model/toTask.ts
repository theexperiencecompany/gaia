import type {
  TaskWatch as ApiWatch,
  TaskDetailResponse,
  TaskResponse,
  TaskRunResponse,
  TaskTriggerResponse,
} from "@shared/api/generated";
import { differenceInCalendarDays, format, parseISO } from "date-fns";
import { DEFAULT_TASK_ICON_COLOR } from "@/features/tasks/icons/taskIconStyle";
import { FAILED_WITH_NO_WORD } from "@/features/tasks/model/failureModel";
import type {
  Task,
  TaskEnds,
  TaskRun,
  TaskWhen,
  WatchView,
} from "@/features/tasks/model/taskModel.types";
import { onWatch } from "@/features/tasks/model/watchModel";
import {
  NO_WHEN,
  onDate,
  onEvent,
  onFollow,
  onSchedule,
  onWebhook,
} from "@/features/tasks/model/whenModel";

const toDay = (iso: string) => format(parseISO(iso), "yyyy-MM-dd");

function endsOf(trigger: TaskTriggerResponse): TaskEnds | undefined {
  if (trigger.max_fires) return { afterRuns: trigger.max_fires };
  // Every watch carries an expiry of its own; it is a limit only on the others.
  if (trigger.expires_at && trigger.kind !== "watch")
    return { onDate: toDay(trigger.expires_at) };
  return undefined;
}

function toWatch(
  watch: ApiWatch,
  trigger: Pick<TaskTriggerResponse, "expires_at" | "fire_count">,
): WatchView {
  return {
    sentence: watch.sentence,
    kind: watch.template,
    source: watch.source,
    condition: watch.condition,
    reading:
      watch.last_value && watch.last_checked_at
        ? { value: watch.last_value, at: watch.last_checked_at }
        : undefined,
    everyMinutes: watch.every_minutes,
    expiresAt: trigger.expires_at ?? undefined,
    blind:
      watch.blind_reason && watch.blind_since
        ? { reason: watch.blind_reason, why: watch.blind_why ?? undefined }
        : undefined,
    alerts: trigger.fire_count,
  };
}

/** A one-time start is late only while it has not happened. */
function atMoment(iso: string, hasStarted: boolean): TaskWhen {
  const moment = parseISO(iso);
  return {
    ...onDate(moment, format(moment, "HH:mm")),
    overdue: !hasStarted && moment < new Date(),
  };
}

/** A trigger as a When. `titleOf` names the task another one follows. */
function whenOf(
  trigger: TaskTriggerResponse,
  titleOf: (id: string) => string | undefined,
): TaskWhen {
  const read = (): TaskWhen => {
    switch (trigger.kind) {
      case "at":
        return trigger.run_at
          ? atMoment(trigger.run_at, trigger.fire_count > 0)
          : NO_WHEN;
      case "schedule": {
        const when = onSchedule(
          trigger.cron ?? "",
          trigger.timezone ?? undefined,
          {
            everyWeeks: trigger.every_weeks,
            weeksFrom: trigger.weeks_from ?? undefined,
          },
        );
        return trigger.next_fire_at
          ? {
              ...when,
              order: differenceInCalendarDays(
                parseISO(trigger.next_fire_at),
                new Date(),
              ),
            }
          : when;
      }
      case "event":
        return onEvent(trigger.trigger_name ?? "", {
          condition: trigger.only_if ?? undefined,
          triggerData: trigger.config ?? undefined,
          app: trigger.integration_id ?? undefined,
          extras: {
            account_id: trigger.account_id,
            conditions: trigger.conditions,
            match: trigger.match,
            action: trigger.action,
            cooldown_seconds: trigger.cooldown_seconds,
            repeat_cooldown: trigger.repeat_cooldown,
          },
        });
      case "webhook":
        return onWebhook({
          url: trigger.webhook_url ?? undefined,
          signing: trigger.webhook?.signing ?? "none",
          lastReceived: trigger.webhook?.last_received_at ?? undefined,
        });
      case "watch":
        return trigger.watch
          ? onWatch(toWatch(trigger.watch, trigger))
          : NO_WHEN;
      case "task":
        return onFollow(
          trigger.after_task_id ?? "",
          titleOf(trigger.after_task_id ?? ""),
        );
    }
  };
  return { ...read(), triggerId: trigger.id, ends: endsOf(trigger) };
}

function dueOf(task: TaskResponse): TaskWhen | undefined {
  if (!task.due_on) return undefined;
  const when = onDate(
    parseISO(task.due_on),
    task.due_time?.slice(0, "HH:mm".length),
  );
  return {
    ...when,
    overdue:
      when.overdue ||
      (Boolean(task.due_time && task.due_at) &&
        parseISO(task.due_at ?? "") < new Date()),
  };
}

/** What only an opened task carries; a row in a list has none of it. */
function panelOf(
  task: TaskResponse | TaskDetailResponse,
  titleOf: (id: string) => string | undefined,
) {
  if (!("checklist" in task))
    return {
      notes: [],
      checklist: [],
      related: [],
      children: [],
      isByGaia: false,
      isFromChat: false,
      isReadOnly: false,
      isInbox: false,
    };
  return {
    body: task.body ?? "",
    source: task.source_url
      ? { app: "gmail", url: task.source_url }
      : undefined,
    notes: task.notes,
    offer: task.suggestion ?? undefined,
    checklist: task.checklist,
    related: task.related,
    children: task.subtasks.map((child) => toTask(child, titleOf)),
    isByGaia: task.origin === "system",
    isFromChat: task.origin === "chat",
    isReadOnly: task.reads_only_from_apps,
    isInbox: task.is_inbox,
    chatId: task.conversation_id ?? undefined,
    lastAnswer: task.last_answer ?? undefined,
  };
}

/** How long what GAIA closed by itself stays on the page. */
const LET_GO_SHOWN_DAYS = 7;

const isLetGoLately = ({ is_tidied, completed_at }: TaskResponse) =>
  is_tidied &&
  completed_at !== null &&
  differenceInCalendarDays(new Date(), parseISO(completed_at)) <
    LET_GO_SHOWN_DAYS;

/** The API's task as the page draws it; an opened one carries the rest of its page too. */
export function toTask(
  task: TaskResponse | TaskDetailResponse,
  titleOf: (id: string) => string | undefined = () => undefined,
): Task {
  const chosen = task.triggers.filter((trigger) => trigger.set_by === "user");
  const due = dueOf(task);
  const [when = NO_WHEN, ...others] = [
    ...(due && task.assignee === "user" ? [due] : []),
    ...chosen.map((trigger) => whenOf(trigger, titleOf)),
    ...(due && task.assignee === "gaia" ? [due] : []),
  ];
  const checks = task.triggers
    .flatMap((trigger) =>
      trigger.set_by === "gaia" ? (trigger.next_fire_at ?? []) : [],
    )
    .sort((a, b) => a.localeCompare(b));
  return {
    ...panelOf(task, titleOf),
    id: task.id,
    createdAt: task.created_at,
    title: task.title,
    assignee: task.assignee === "gaia" ? "gaia" : "you",
    state: task.state === "on_demand" ? "standing" : task.state,
    isOnDemand: task.state === "on_demand",
    when: task.state === "done" ? { ...when, overdue: false } : when,
    others,
    need: task.needs ?? undefined,
    ask: task.ask ?? undefined,
    goingOut: task.going_out ?? undefined,
    asksAgainAt: task.asks_again_at ?? undefined,
    carryingOut: task.carrying_out ?? undefined,
    closesAt: task.closes_at ?? undefined,
    isTidied: isLetGoLately(task),
    waitingFor: task.waiting_for ?? undefined,
    nextCheck: checks[0],
    nextRun: task.triggers
      .flatMap((trigger) => trigger.next_fire_at ?? [])
      .toSorted()[0],
    apps: task.apps.map((app) => ({
      id: app.integration_id,
      name: app.name,
      isConnected: app.is_connected,
    })),
    pauseReason: task.pause_reason ?? undefined,
    priority: task.priority,
    flags: task.flags,
    parentId: task.parent_id ?? undefined,
    parentTitle: task.parent_title ?? undefined,
    icon:
      task.icon || task.icon_color
        ? {
            name: task.icon ?? undefined,
            color: task.icon_color ?? DEFAULT_TASK_ICON_COLOR,
          }
        : undefined,
    progress: task.progress,
    failure: task.failure ?? undefined,
    runCount: task.run_count,
    delivery: task.delivery ?? "now",
    channel: task.delivery_channel ?? undefined,
    isReminder: task.is_reminder,
    isDoneToday:
      task.completed_at !== null &&
      differenceInCalendarDays(new Date(), parseISO(task.completed_at)) === 0,
  };
}

const OUTCOMES: Record<string, TaskRun["outcome"]> = {
  success: "success",
  failed: "failed",
  stopped: "stopped",
  running: "running",
};

const RUN_SUMMARY: Record<TaskRun["outcome"], string> = {
  success: "Done",
  failed: FAILED_WITH_NO_WORD,
  stopped: "stopped it",
  skipped: "Skipped",
  running: "Working on it",
};

export function toRun(run: TaskRunResponse): TaskRun {
  const outcome = OUTCOMES[run.status] ?? "skipped";
  return {
    id: run.id,
    startedAt: run.started_at,
    outcome,
    summary: run.summary || RUN_SUMMARY[outcome],
    trace: run.calls.map((call, at) => ({
      id: `${run.id}-${at}`,
      app: call.app ?? undefined,
      text: call.label,
      hasFailed: call.failed,
    })),
    conversationId: run.conversation_id ?? undefined,
  };
}
