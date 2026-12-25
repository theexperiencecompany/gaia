import type { AskFact, AskGroup } from "@shared/api/generated";
import { format, parseISO } from "date-fns";

import type { Task, TaskWhen } from "@/features/tasks/model/taskModel.types";

/** A task with something on it that waits for you. */
export type AskingTask = Task & { ask: NonNullable<Task["ask"]> };

export const isAsking = (task: Task): task is AskingTask =>
  task.ask !== undefined;

/** What there is to do, in the order the list shows it. */
const GROUPS: { key: AskGroup; title: string }[] = [
  { key: "decide", title: "Decide" },
  { key: "reply", title: "Reply" },
  { key: "fix", title: "Fix" },
  { key: "follow_up", title: "Follow up" },
];

/** The date a task must be done by, whichever of its Whens says so. */
const dueOf = (task: Task): TaskWhen | undefined =>
  [task.when, ...task.others].find(
    (when) => when.kind === "at" && when.date && !when.triggerId,
  );

const nearestFirst = (a: Task, b: Task) =>
  (dueOf(a)?.order ?? Number.POSITIVE_INFINITY) -
    (dueOf(b)?.order ?? Number.POSITIVE_INFINITY) || 0;

/** The asks under what there is to do about them, nearest deadline first; an empty group is left out. */
export const groupsOf = (tasks: AskingTask[]) =>
  GROUPS.map(({ key, title }) => ({
    key,
    title,
    tasks: tasks.filter((task) => task.ask.group === key).sort(nearestFirst),
  })).filter((group) => group.tasks.length > 0);

/** "Today by 12 PM", "By Friday", "By January 5"; unset when nothing is due. */
export function dueWords(
  task: Task,
): { text: string; isPressing: boolean } | undefined {
  const due = dueOf(task);
  if (!due?.date) return undefined;
  const day = parseISO(due.date);
  const away = due.order ?? 0;
  const time = due.time && parseISO(`${due.date}T${due.time}`);
  const clock =
    time && format(time, time.getMinutes() === 0 ? "h a" : "h:mm a");
  if (away < 0) return { text: "Overdue", isPressing: true };
  if (away === 0)
    return { text: clock ? `Today by ${clock}` : "Today", isPressing: true };
  if (away === 1) return { text: "By tomorrow", isPressing: false };
  return {
    text: `By ${format(day, away < 7 ? "EEEE" : "MMMM d")}`,
    isPressing: false,
  };
}

export interface TextPart {
  text: string;
  /** Where these words were read; unset for the rest of the sentence. */
  fact?: AskFact;
}

/** Cuts a sentence at the facts in it, so each can show where it comes from. */
export function cutAtFacts(text: string, facts: AskFact[]): TextPart[] {
  const found = facts
    .map((fact) => ({
      fact,
      at: text.toLowerCase().indexOf(fact.text.toLowerCase()),
    }))
    .filter(({ at }) => at !== -1)
    .sort((a, b) => a.at - b.at);
  const parts: TextPart[] = [];
  let read = 0;
  for (const { fact, at } of found) {
    // Two facts on the same words: the first one has them.
    if (at < read) continue;
    if (at > read) parts.push({ text: text.slice(read, at) });
    read = at + fact.text.length;
    parts.push({ text: text.slice(at, read), fact });
  }
  if (read < text.length) parts.push({ text: text.slice(read) });
  return parts;
}
