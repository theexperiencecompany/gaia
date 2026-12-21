/**
 * Rules (web_todos.list_read_never_undoes_write, created_todo_shows_once, failed_delete_restores):
 * once no todo write is in flight, the list shows exactly the todos the server holds: a list
 * read that started before a create, edit or delete never undoes it when it lands after it, a
 * created todo shows once, and a refused delete puts the todo back once.
 *
 * Covers libs/shared/ts/src/todos/store.ts (loadTodos :186, createTodo :210, updateTodo :262,
 * deleteTodo :289), the store web's todo list, inbox and modal share. The real store runs against
 * an API whose every request stays open until the model settles it.
 *
 * Fails on the store today (repro: /Users/aryan/gaia-models/web_todo_list_read/repro.mts, four
 * cases), so it belongs in awaiting_founder/ once it runs. Needs tla 0.0.22 (open requests'
 * pending promises in state); NOT RUN on 0.0.21, so no mutant proof beyond the repro.
 *
 * Bounds: one existing todo "a"; at most one list read, one create, one edit or delete.
 */
import type { TodoApiClient } from "../../../../libs/shared/ts/src/todos/apiClient";
import { createTodoStore } from "../../../../libs/shared/ts/src/todos/store";
import type {
  Todo,
  TodoCounts,
} from "../../../../libs/shared/ts/src/types/todo";

const COUNTS = {
  inbox: 1,
  today: 0,
  upcoming: 0,
  completed: 0,
  overdue: 0,
} as TodoCounts;

type Row = { id: string; title: string };
interface Request {
  kind: "read" | "create" | "update" | "delete";
  snapshot: Row[];
  resolve: (value: never) => void;
  reject: (error: Error) => void;
  isSettled: boolean;
}

let server: Row[] = [{ id: "a", title: "a" }];
let open = 0;
const requests: Request[] = [];

const openRequest = <T>(kind: Request["kind"]) =>
  new Promise<T>((resolve, reject) => {
    requests.push({
      kind,
      snapshot: server.map((row) => ({ ...row })),
      resolve: resolve as (value: never) => void,
      reject,
      isSettled: false,
    });
    open += 1;
  });

const api = {
  getAllTodos: () => openRequest<Todo[]>("read"),
  createTodo: () => openRequest<Todo>("create"),
  updateTodo: () => openRequest<Todo>("update"),
  deleteTodo: () => openRequest<void>("delete"),
  getTodoCounts: () => Promise.resolve(COUNTS),
} as unknown as TodoApiClient;

const store = createTodoStore(api);
store.getState().setTodos(server as unknown as Todo[]);

const used = { read: false, write: false };
const swallow = (promise: Promise<unknown>) => promise.catch(() => undefined);

export const startRead = () => {
  if (used.read) return;
  used.read = true;
  swallow(store.getState().loadTodos());
};
export const create = () => {
  if (used.write) return;
  used.write = true;
  swallow(store.getState().createTodo({ title: "new" } as never));
};
export const rename = () => {
  if (used.write) return;
  used.write = true;
  swallow(store.getState().updateTodo("a", { title: "b" } as never));
};
export const remove = () => {
  if (used.write) return;
  used.write = true;
  swallow(store.getState().deleteTodo("a"));
};

export const settle = (index: 0 | 1, isError: boolean) => {
  const request = requests[index];
  if (!request || request.isSettled) return;
  request.isSettled = true;
  open -= 1;
  if (request.kind === "read") {
    request.resolve(request.snapshot as never);
    return;
  }
  if (isError) {
    request.reject(new Error("rejected"));
    return;
  }
  if (request.kind === "create") {
    server = [{ id: "srv", title: "new" }, ...server];
    request.resolve(server[0] as never);
  } else if (request.kind === "update") {
    server = server.map((row) =>
      row.id === "a" ? { ...row, title: "b" } : row,
    );
    request.resolve(server[0] as never);
  } else {
    server = server.filter((row) => row.id !== "a");
    request.resolve(undefined as never);
  }
};

export const quiescentListMatchesServer = () => {
  if (open > 0) return true;
  const shown = store
    .getState()
    .todos.map((t) => `${t.id}:${t.title}`)
    .sort();
  const held = server.map((t) => `${t.id}:${t.title}`).sort();
  return JSON.stringify(shown) === JSON.stringify(held);
};
