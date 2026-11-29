import { Component, Mount } from "@effect/ui";
import { Effect, Schema, Stream } from "effect";

/**
 * The Todos page renders inside the Effect root, but the header that shows the
 * page title and task count is React shell code outside it. The list publishes
 * that summary here, and the shell's `useSyncExternalStore` subscription reads
 * it. One rule decides the count (`todosShellCount`), so the header cannot
 * drift from the list it sits above.
 */

/** The summary the React shell header renders above an Effect Todos list. */
export const TodosShellSummary = Schema.Struct({
  /** Identifies the mount that owns this snapshot, so a late unmount cannot clear a newer one. */
  token: Schema.Number,
  count: Schema.Number,
  projectName: Schema.NullOr(Schema.String),
});

export type TodosShellSummary = typeof TodosShellSummary.Type;

/**
 * The header's count for a list: the completed view counts every row; every
 * other view counts the open rows, which is what the React list hands it.
 */
export const todosShellCount = (
  todos: ReadonlyArray<{ readonly completed: boolean }>,
  completedView: boolean,
): number =>
  completedView ? todos.length : todos.filter((todo) => !todo.completed).length;

let current: TodosShellSummary | null = null;
const listeners = new Set<() => void>();
let lastToken = 0;

const notify = () => {
  for (const listener of listeners) listener();
};

const sameSummary = (
  left: TodosShellSummary,
  right: TodosShellSummary,
): boolean =>
  left.token === right.token &&
  left.count === right.count &&
  left.projectName === right.projectName;

/** Replaces the summary the header reads. A no-op when nothing changed. */
export const publishTodosShellSummary = (summary: TodosShellSummary): void => {
  if (current !== null && sameSummary(current, summary)) return;
  current = summary;
  notify();
};

/** Clears the summary only when the mount that owns it is still the current one. */
export const clearTodosShellSummary = (token: number): void => {
  if (current?.token !== token) return;
  current = null;
  notify();
};

export const getTodosShellSummary = (): TodosShellSummary | null => current;

export const subscribeTodosShellSummary = (
  listener: () => void,
): (() => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

const nextToken = (): number => {
  lastToken += 1;
  return lastToken;
};

export const TodosShellMountArgs = Schema.Struct({
  completedView: Schema.Boolean,
  count: Schema.Number,
  projectName: Schema.NullOr(Schema.String),
});

export type TodosShellMountArgs = typeof TodosShellMountArgs.Type;

/**
 * Publishes the list summary whenever the page's filters or rows change.
 * `changes` starts with the current args, so the first paint publishes too.
 * The summary is cleared when the page unmounts, unless a newer mount owns it.
 */
export const PublishTodosShell = Mount.make(
  "Todos/PublishTodosShell",
  { args: TodosShellMountArgs },
  (_node, _args, changes) =>
    Effect.gen(function* () {
      const token = yield* Effect.acquireRelease(
        Effect.sync(nextToken),
        (owned) => Effect.sync(() => clearTodosShellSummary(owned)),
      );

      return yield* Stream.runForEach(changes, ({ count, projectName }) =>
        Effect.sync(() =>
          publishTodosShellSummary({ token, count, projectName }),
        ),
      ).pipe(Effect.as(Component.noop));
    }),
);
