import type {
  DueInput,
  TaskCreateRequest,
  TaskUpdateRequest,
} from "@shared/api/generated";
import { endOfDay, parseISO } from "date-fns";

import type {
  Task,
  TaskEnds,
  TaskWhen,
  WatchView,
} from "@/features/tasks/model/taskModel.types";

export type TriggerRequest = NonNullable<TaskCreateRequest["triggers"]>[number];

/** When GAIA starts on a day that was given no time. */
const DEFAULT_START = "09:00";

/** "9:00" as the API's clock time; the editor writes an hour without its zero. */
const clockOf = (time: string) => time.padStart("HH:mm".length, "0");

const limitsOf = (ends: TaskEnds | undefined) => ({
  max_fires: ends?.afterRuns ?? null,
  expires_at: ends?.onDate
    ? endOfDay(parseISO(ends.onDate)).toISOString()
    : null,
});

const watchRequest = (watch: WatchView, ends?: TaskEnds): TriggerRequest => ({
  kind: "watch",
  sentence: watch.sentence,
  template: watch.kind,
  source: watch.source,
  condition: watch.condition,
  every_minutes: watch.everyMinutes,
  ...limitsOf(ends),
});

/** What the API stores for a When; nothing for one that is no trigger, such as a to-do's date. */
export function triggerOf(
  when: TaskWhen,
  assignee: Task["assignee"],
): TriggerRequest | undefined {
  const limits = limitsOf(when.ends);
  switch (when.kind) {
    case "at":
      return assignee === "gaia" && when.date
        ? {
            kind: "at",
            run_at: parseISO(
              `${when.date}T${clockOf(when.time ?? DEFAULT_START)}`,
            ).toISOString(),
          }
        : undefined;
    case "schedule":
      return {
        kind: "schedule",
        cron: when.cron ?? "",
        timezone: when.timezone ?? null,
        every_weeks: when.everyWeeks,
        weeks_from: when.weeksFrom,
        ...limits,
      };
    case "event":
      if (when.webhook)
        return {
          kind: "webhook",
          signing: when.webhook.signing,
          secret: when.webhook.secret ?? null,
          ...limits,
        };
      return {
        kind: "event",
        trigger_name: when.trigger ?? "",
        config: when.triggerData,
        only_if: when.condition ?? null,
        ...when.extras,
        ...limits,
      };
    case "watch":
      return when.watch && watchRequest(when.watch, when.ends);
    case "follow":
      return {
        kind: "task",
        after_task_id: when.afterTaskId ?? "",
        ...limits,
      };
    case "anytime":
      return undefined;
  }
}

/** Your own to-do's date is a due date; GAIA's is when it starts. */
export const dueOf = (
  when: TaskWhen,
  assignee: Task["assignee"],
): DueInput | null =>
  assignee === "you" && when.kind === "at" && when.date
    ? { on: when.date, time: when.time ? clockOf(when.time) : null }
    : null;

/** The page's edits that are one field of the task each. */
const FIELDS: {
  [K in keyof Task]?: (value: Task[K]) => TaskUpdateRequest;
} = {
  title: (title) => ({ title }),
  body: (body) => ({ body: body?.trim() ? body : null }),
  priority: (priority) => ({ priority }),
  delivery: (delivery) => ({ delivery }),
  channel: (channel) => ({ delivery_channel: channel ?? null }),
  isReminder: (is_reminder) => ({ is_reminder }),
  isReadOnly: (reads_only_from_apps) => ({ reads_only_from_apps }),
  icon: (icon) => ({
    icon: icon?.name ?? null,
    icon_color: icon?.color ?? null,
  }),
  offer: () => ({ dismisses_suggestion: true }),
  latestRun: (run) => ({ seen_run_id: run?.id ?? null }),
  // Switching one back on, the server works out where it stands.
  state: (state) =>
    state === "done" || state === "open"
      ? { is_done: state === "done" }
      : { is_paused: state === "paused" },
};

const fieldOf = <K extends keyof Task>(
  key: K,
  patch: Partial<Task>,
): TaskUpdateRequest =>
  key in patch ? (FIELDS[key]?.(patch[key] as Task[K]) ?? {}) : {};

/** The fields an edit changes, as the API takes them. A name left empty is not saved. */
export function fieldsOf(patch: Partial<Task>): TaskUpdateRequest {
  const { title, ...fields }: TaskUpdateRequest = Object.assign(
    {},
    ...(Object.keys(FIELDS) as (keyof Task)[]).map((key) =>
      fieldOf(key, patch),
    ),
  );
  return title?.trim() ? { ...fields, title } : fields;
}
