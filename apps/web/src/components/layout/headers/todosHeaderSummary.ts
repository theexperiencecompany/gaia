import type { TodosShellSummary } from "@heygaia/effect-ui/pages/todos/todosShell";

/**
 * What the Todos header shows. The React branch derives it from the todo
 * store; the Effect branch derives it from the summary its list publishes
 * through `todosShell.ts`. Both branches go through this one function so the
 * title and count cannot disagree about which list they describe.
 */
export interface TodosHeaderTodo {
  readonly completed: boolean;
}

export interface TodosHeaderProject {
  readonly id: string;
  readonly name: string;
}

export interface TodosHeaderInput {
  readonly pathname: string;
  readonly projectId: string | null;
  readonly priority: string | null;
  readonly projects: readonly TodosHeaderProject[];
  readonly todos: readonly TodosHeaderTodo[];
  readonly counts?: {
    readonly completed: number;
    readonly today: number;
    readonly upcoming: number;
  };
  readonly effectSummary: TodosShellSummary | null;
  readonly effectRoute: boolean;
}

export interface TodosHeaderResult {
  readonly pageTitle: string;
  readonly taskCount: number;
}

const capitalize = (value: string): string =>
  value.charAt(0).toUpperCase() + value.slice(1);

export function todosHeaderSummary({
  pathname,
  projectId,
  priority,
  projects,
  todos,
  counts,
  effectSummary,
  effectRoute,
}: TodosHeaderInput): TodosHeaderResult {
  let title = "Inbox";

  if (pathname === "/todos/today") {
    title = "Today";
  } else if (pathname === "/todos/upcoming") {
    title = "Upcoming";
  } else if (pathname === "/todos/completed") {
    title = "Completed";
  } else if (pathname.startsWith("/todos/priority/")) {
    const priorityValue = priority || pathname.split("/").pop();
    if (priorityValue) title = `${capitalize(priorityValue)} Priority`;
  } else if (pathname.startsWith("/todos/label/")) {
    const labelValue = pathname.split("/").pop();
    if (labelValue) title = capitalize(decodeURIComponent(labelValue));
  } else if (projectId || pathname.startsWith("/todos/project/")) {
    const id = projectId || pathname.split("/").pop();
    const project = projects.find((candidate) => candidate.id === id);
    title =
      project?.name ||
      (effectRoute ? effectSummary?.projectName : null) ||
      "Project";
  }

  const taskCount =
    effectRoute && effectSummary !== null
      ? effectSummary.count
      : pathname === "/todos/completed"
        ? (counts?.completed ?? todos.length)
        : pathname === "/todos/today"
          ? (counts?.today ?? todos.filter((todo) => !todo.completed).length)
          : pathname === "/todos/upcoming"
            ? (counts?.upcoming ??
              todos.filter((todo) => !todo.completed).length)
            : todos.filter((todo) => !todo.completed).length;

  return { pageTitle: title, taskCount };
}
