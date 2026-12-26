import { standsOut } from "@/features/tasks/model/failureModel";
import { isRepeating } from "@/features/tasks/model/taskModel";
import type {
  Assignee,
  Task,
  TaskAppRef,
} from "@/features/tasks/model/taskModel.types";

export type SortKey = "due" | "priority" | "newest" | "name";

/** How the Tasks page is ordered and what it leaves out. */
export interface TaskView {
  /** Words in a task's name or checklist. Finished and disabled tasks are searched too. */
  query: string;
  sort: SortKey;
  owner: Assignee | "all";
  /** An app's id, or every app. */
  app: string;
  showDone: boolean;
  showOff: boolean;
}

export const DEFAULT_VIEW: TaskView = {
  query: "",
  sort: "due",
  owner: "all",
  app: "all",
  showDone: false,
  showOff: true,
};

const END_OF_DAY = "24:00";

const PRIORITY_RANK = { high: 0, medium: 1, low: 2, none: 3 } as const;

/** Soonest first: overdue, today, upcoming, then tasks with no date; within a day by the clock, and with no time last. */
const byDate = (a: Task, b: Task) =>
  (a.when.order ?? Number.POSITIVE_INFINITY) -
    (b.when.order ?? Number.POSITIVE_INFINITY) ||
  (a.when.time ?? END_OF_DAY).localeCompare(b.when.time ?? END_OF_DAY);

/** Tasks in the chosen order; "newest" is the order they already come in. */
export function sorted(tasks: Task[], sort: SortKey): Task[] {
  if (sort === "newest") return tasks;
  return [...tasks].sort((a, b) => {
    if (sort === "name") return a.title.localeCompare(b.title);
    if (sort === "priority")
      return (
        PRIORITY_RANK[a.priority] - PRIORITY_RANK[b.priority] || byDate(a, b)
      );
    return byDate(a, b);
  });
}

/** The search is the server's, which reads the checklist too; the rest narrows what it sent. */
export const matchesView = (task: Task, view: TaskView) =>
  (view.owner === "all" || task.assignee === view.owner) &&
  (view.app === "all" ||
    task.apps.some((app) => app.id === view.app) ||
    task.when.app === view.app);

/** The apps the tasks use, by name. */
export const appsIn = (tasks: Task[]): TaskAppRef[] =>
  [
    ...new Map(
      tasks.flatMap((task) => task.apps.map((app) => [app.id, app] as const)),
    ).values(),
  ].sort((a, b) => a.name.localeCompare(b.name));

export const isDefaultView = (view: TaskView) =>
  (Object.keys(DEFAULT_VIEW) as (keyof TaskView)[]).every(
    (key) => view[key] === DEFAULT_VIEW[key],
  );

/** One owner's rows in the order they are listed. */
export interface Listed {
  /** What did not work and wants a look, then by date; a new task is typed where undated ones begin and lands there, otherwise on top. */
  dated: Task[];
  /** The undated ones, then today's finished ones, then older ones when the view shows them. */
  undated: Task[];
  /** Repeating ones never finish, so they stand apart, the ones switched off last. */
  repeating: Task[];
}

/** Puts one owner's tasks in the order they are read in. */
export function listed(tasks: Task[], view: TaskView): Listed {
  const isSearching = view.query.trim() !== "";
  const open = sorted(
    tasks.filter((task) => task.state !== "done"),
    view.sort,
  );
  const done = tasks.filter((task) => task.state === "done");
  const earlier =
    view.showDone || isSearching
      ? done.filter((task) => !task.isDoneToday)
      : [];
  const failed = open.filter(standsOut);
  const rest = open.filter((task) => !standsOut(task));
  const oneOff = rest.filter((task) => !isRepeating(task.when));
  const isDated = (task: Task) =>
    view.sort === "due" && task.when.order !== undefined;
  const repeating = rest.filter((task) => isRepeating(task.when));
  const running = repeating.filter((task) => task.state !== "paused");
  const turnedOff = repeating.filter((task) => task.state === "paused");
  // With nothing running, the ones switched off are the whole list, so they show.
  const isAllShown = view.showOff || isSearching || running.length === 0;
  return {
    dated: [...failed, ...oneOff.filter(isDated)],
    undated: [
      ...oneOff.filter((task) => !isDated(task)),
      ...done.filter((task) => task.isDoneToday),
      ...earlier,
    ],
    repeating: isAllShown ? [...running, ...turnedOff] : running,
  };
}
