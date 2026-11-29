"use client";

import {
  getTodosShellSummary,
  subscribeTodosShellSummary,
  type TodosShellSummary,
} from "@heygaia/effect-ui/pages/todos/todosShell";
import { useSyncExternalStore } from "react";

const serverSnapshot = (): TodosShellSummary | null => null;

/** The Todos summary the Effect list publishes for the React shell header. */
export function useTodosShellSummary(): TodosShellSummary | null {
  return useSyncExternalStore(
    subscribeTodosShellSummary,
    getTodosShellSummary,
    serverSnapshot,
  );
}
