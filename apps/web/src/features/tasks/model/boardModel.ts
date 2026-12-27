import { groupsOf, isAsking } from "@/features/tasks/model/askModel";
import { isListed, isYours } from "@/features/tasks/model/taskModel";
import type { Task } from "@/features/tasks/model/taskModel.types";
import {
  listed,
  matchesView,
  type TaskView,
} from "@/features/tasks/model/viewModel";

/** The tasks a view lets through, by where the page shows each: once, and under what you do about it. */
export function boardOf(tasks: Task[], view: TaskView) {
  const matching = tasks.filter((task) => matchesView(task, view));
  const old = matching.filter(({ closesAt }) => closesAt !== undefined);
  const letGo = matching.filter(({ isTidied }) => isTidied);
  const shown = matching.filter(
    ({ closesAt, isTidied }) => closesAt === undefined && !isTidied,
  );
  const askGroups = groupsOf(shown.filter(isAsking));
  const quiet = shown.filter((task) => isListed(task) && !isAsking(task));
  return {
    askGroups,
    needsYou: askGroups.flatMap((group) => group.items),
    mine: quiet.filter(isYours),
    gaias: quiet.filter((task) => !isYours(task)),
    /** Nobody touches these, so GAIA closes them soon unless you keep them. */
    old,
    /** GAIA closed these lately, and one press brings each back. */
    letGo,
  };
}

/** The rows of the section a task is in, from top to bottom as the page has them. */
export function rowsAround(
  taskId: string | null,
  sections: Task[][],
  view: TaskView,
): Task[] {
  const own = sections.find((tasks) => tasks.some(({ id }) => id === taskId));
  if (!own) return [];
  const { dated, undated, repeating } = listed(own, view);
  return [...dated, ...undated, ...repeating];
}
