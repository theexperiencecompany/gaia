import type {
  Assignee,
  Delivery,
  Task,
  TaskAppRef,
  TaskWhen,
} from "@/features/tasks/model/taskModel.types";

export function isRepeating(when: TaskWhen): boolean {
  return when.kind === "schedule" || when.kind === "event";
}

/** Has a single due moment, so priority means something: not a repeat, an event or a watch. */
export function takesPriority(when: TaskWhen): boolean {
  return !isRepeating(when) && when.kind !== "watch";
}

export const missingApps = (task: Pick<Task, "apps">): TaskAppRef[] =>
  task.apps.filter((app) => !app.isConnected);

/** Whether a due time gives a reminder its moment; a bare date only has a day. */
const hasMoment = (when: TaskWhen) =>
  when.kind === "schedule" || (when.kind === "at" && Boolean(when.time));

/** The ways you can hear about a task. "Now" on your own to-do needs a time to be now at. */
export const deliveriesFor = (
  assignee: Assignee,
  when: TaskWhen,
): Delivery[] =>
  assignee === "gaia" || hasMoment(when)
    ? ["now", "brief", "silent"]
    : ["brief", "silent"];

/** How you will hear about it: what you chose, or that day's brief for a date without a time. */
export const deliveryOf = ({
  assignee,
  when,
  delivery,
}: Pick<Task, "assignee" | "when" | "delivery">): Delivery =>
  deliveriesFor(assignee, when).includes(delivery) ? delivery : "brief";

/**
 * Whether the next step is yours: a to-do of your own, or something GAIA follows
 * that only you can do, like an invoice to pay. One that asks you something stands under Needs you.
 */
export const isYours = (task: Pick<Task, "assignee" | "flags" | "ask">) =>
  task.assignee === "you" ||
  (!task.ask && task.flags.includes("action_needed"));

/** A subtask is read in its parent, but for the mail GAIA found that is yours to act on. */
export const isListed = (
  task: Pick<Task, "assignee" | "flags" | "ask" | "parentId">,
) => !task.parentId || (task.assignee === "gaia" && isYours(task));
