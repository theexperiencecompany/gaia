/**
 * Rule: once no todo write is in flight, the list shows exactly the todos the server
 * holds, with the server's values, so a write the server rejected never shows as saved
 * and a write it saved is never undone on screen.
 *
 * Covers libs/shared/ts/src/todos/store.ts (updateTodo, deleteTodo: optimistic change,
 * then keep the server's answer or roll back), the store web's todo list, inbox and
 * modal share (apps/web/src/stores/todoStore.ts). The real store runs against an API
 * whose every request stays open until the model settles it, ok or rejected, in any order.
 *
 * Fails on the store today (ledger #12), so it stays out of CI until the founder decides
 * the fix. Needs tla 0.0.22, which keeps the open requests' pending promises in state.
 *
 * Bounds: one todo; up to two edits (each sets the title or flips completed) and one
 * delete, each answered once. Count refreshes answer at once: counts are not in the rule.
 */

import type { TodoApiClient } from "../../../../libs/shared/ts/src/todos/apiClient";
import { createTodoStore } from "../../../../libs/shared/ts/src/todos/store";
import type {
  Todo,
  TodoCounts,
  TodoUpdate,
} from "../../../../libs/shared/ts/src/types/todo";

const TODO_ID = "t1";
const MAX_WRITES = 3;
const COUNTS = {
  inbox: 1,
  today: 0,
  upcoming: 0,
  completed: 0,
  overdue: 0,
} as TodoCounts;

type Shown = { title: string; completed: boolean };

interface Request {
  kind: "update" | "delete";
  update: TodoUpdate;
  resolve: (todo: Todo) => void;
  reject: (error: Error) => void;
  isSettled: boolean;
}

const todoOf = (shown: Shown): Todo =>
  ({ id: TODO_ID, ...shown }) as unknown as Todo;

/** The server's copy; null once it deleted the todo. */
let server: Shown | null = { title: "a", completed: false };
let writes = 0;
let open = 0;
const requests: Request[] = [];

const openRequest = (kind: Request["kind"], update: TodoUpdate) =>
  new Promise<Todo>((resolve, reject) => {
    requests.push({ kind, update, resolve, reject, isSettled: false });
    open += 1;
  });

const api = {
  updateTodo: (_id: string, update: TodoUpdate) =>
    openRequest("update", update),
  deleteTodo: (_id: string) => openRequest("delete", {}).then(() => undefined),
  getTodoCounts: () => Promise.resolve(COUNTS),
} as unknown as TodoApiClient;

const store = createTodoStore(api);
store.getState().setTodos([todoOf({ title: "a", completed: false })]);

const shownTodo = () =>
  store.getState().todos.find((todo) => todo.id === TODO_ID);

const write = (start: () => Promise<unknown>) => {
  if (writes >= MAX_WRITES || !shownTodo()) return;
  writes += 1;
  // A rejected write rethrows to its caller, which shows the error; the rule is the list.
  start().catch(() => undefined);
};

export const rename = (title: "b" | "c") =>
  write(() => store.getState().updateTodo(TODO_ID, { title }));

export const toggle = () => {
  const todo = shownTodo();
  if (!todo) return;
  write(() =>
    store.getState().updateTodo(TODO_ID, { completed: !todo.completed }),
  );
};

export const remove = () => write(() => store.getState().deleteTodo(TODO_ID));

export const settle = (index: 0 | 1 | 2, isError: boolean) => {
  const request = requests[index];
  if (!request || request.isSettled) return;
  request.isSettled = true;
  open -= 1;
  if (isError || server === null) {
    request.reject(new Error("rejected"));
    return;
  }
  if (request.kind === "delete") server = null;
  else server = { ...server, ...(request.update as Partial<Shown>) };
  request.resolve(todoOf(server ?? { title: "", completed: false }));
};

export const settledListMatchesServer = () => {
  if (open > 0) return true;
  const todo = shownTodo() as unknown as Shown | undefined;
  if (server === null) return todo === undefined;
  return (
    todo !== undefined &&
    todo.title === server.title &&
    todo.completed === server.completed
  );
};
