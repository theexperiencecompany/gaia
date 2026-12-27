import { format, isThisYear, parseISO } from "date-fns";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { checkDay } from "@/features/tasks/model/whenModel";

/** "Nobody has touched these for two weeks. GAIA closes them on Sunday unless you keep them." */
export function closesLine(tasks: Task[]): string {
  const soonest = tasks
    .flatMap(({ closesAt }) => closesAt ?? [])
    .toSorted((a, b) => a.localeCompare(b))
    .at(0);
  const [these, them] = tasks.length > 1 ? ["these", "them"] : ["this", "it"];
  const day = soonest ? ` ${onDayOf(soonest)}` : "";
  return `Nobody has touched ${these} for two weeks. GAIA closes ${them}${day} unless you keep ${them}.`;
}

const onDayOf = (iso: string) => {
  const day = checkDay(iso);
  return /^(today|tomorrow)/.test(day) ? day.split(" ")[0] : `on ${day}`;
};

/** "since Nov 3": when you gave it. */
export function leftSince({ createdAt }: Task): string {
  const made = parseISO(createdAt);
  return `since ${format(made, isThisYear(made) ? "MMM d" : "MMM d, yyyy")}`;
}
