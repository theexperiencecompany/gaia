"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import RightSidebarPanel from "@/components/layout/sidebar/RightSidebarPanel";
import { TodoSidebar } from "@/components/layout/sidebar/right-variants/TodoSidebar";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { Skeleton } from "@/components/ui/skeleton";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { todoApi } from "@/features/todo/api/todoApi";
import TodoList from "@/features/todo/components/TodoList";
import { useTodoData } from "@/features/todo/hooks/useTodoData";
import { useUrlTodoSelection } from "@/features/todo/hooks/useUrlTodoSelection";
import { changesListMembership } from "@/features/todo/utils/listMembership";
import { useTodoStore } from "@/stores/todoStore";
import type {
  Project,
  Todo,
  TodoFilters,
  TodoUpdate,
} from "@/types/features/todoTypes";

function TodoItemSkeleton() {
  return (
    <div className="w-full p-2 pl-3 pt-6">
      <div className="flex items-start gap-3">
        {/* Checkbox */}
        <Skeleton className="mt-1 h-5 w-5 rounded-full bg-zinc-700" />
        {/* Content */}
        <div className="min-w-0 flex-1">
          <Skeleton className="h-5 w-3/5 bg-zinc-700" />
          <Skeleton className="mt-2 h-3 w-2/5 bg-zinc-700" />
          <div className="mt-3 flex flex-wrap items-center gap-1">
            <Skeleton className="h-6 w-24 rounded-lg bg-zinc-700" />
            <Skeleton className="h-6 w-20 rounded-lg bg-zinc-700" />
            <Skeleton className="h-6 w-16 rounded-lg bg-zinc-700" />
            <Skeleton className="h-6 w-28 rounded-lg bg-zinc-700" />
            <Skeleton className="h-6 w-14 rounded-lg bg-zinc-700" />
          </div>
        </div>
        {/* Workflow category icons — matches real 22x22 in min-w-7 containers */}
        <div className="flex min-h-8 items-center -space-x-1.5 self-center">
          <div
            className="relative flex min-w-7 items-center justify-center"
            style={{ rotate: "8deg" }}
          >
            <Skeleton className="h-[22px] w-[22px] rounded-md bg-zinc-700" />
          </div>
          <div
            className="relative flex min-w-7 items-center justify-center"
            style={{ rotate: "-8deg" }}
          >
            <Skeleton className="h-[22px] w-[22px] rounded-md bg-zinc-700" />
          </div>
          <div
            className="relative flex min-w-7 items-center justify-center"
            style={{ rotate: "8deg" }}
          >
            <Skeleton className="h-[22px] w-[22px] rounded-md bg-zinc-700" />
          </div>
        </div>
      </div>
    </div>
  );
}

const SKELETON_KEYS = ["sk-1", "sk-2", "sk-3", "sk-4", "sk-5", "sk-6"];

function TodoListSkeleton() {
  return (
    <div className="flex w-full justify-center">
      <div className="w-full">
        {SKELETON_KEYS.map((key) => (
          <TodoItemSkeleton key={key} />
        ))}
      </div>
    </div>
  );
}

interface TodoListPageProps {
  filters?: TodoFilters;
}

/**
 * Renders the currently selected todo into the right sidebar. Mounted below the
 * loading early-return so its sidebar element is never built for skeleton-only
 * renders. Mounting the panel opens the sidebar; unmounting closes it.
 */
function SelectedTodoSidebarPanel({
  selectedTodoId,
  todos,
  fetchedTodo,
  notFoundId,
  projects,
  onUpdate,
  onDelete,
  clearSelection,
}: Readonly<{
  selectedTodoId: string | null;
  todos: Todo[];
  fetchedTodo: Todo | null;
  notFoundId: string | null;
  projects: Project[];
  onUpdate: (todoId: string, updates: TodoUpdate) => Promise<void>;
  onDelete: (todoId: string) => Promise<void>;
  clearSelection: () => void;
}>) {
  // Find the selected task: prefer the loaded list, fall back to the item
  // fetched by id for deep links that point outside the current view.
  const selectedTodo = useMemo(() => {
    if (!selectedTodoId) return null;
    const inList = todos.find((t) => t.id === selectedTodoId);
    if (inList) return inList;
    return fetchedTodo?.id === selectedTodoId ? fetchedTodo : null;
  }, [selectedTodoId, todos, fetchedTodo]);

  // Confirmed missing (deleted/stale, fetch returned 404) - clear selection.
  // While a deep-linked task is still being fetched we leave the selection
  // intact so the sidebar opens once it resolves.
  useEffect(() => {
    if (selectedTodoId && notFoundId === selectedTodoId) clearSelection();
  }, [selectedTodoId, notFoundId, clearSelection]);

  if (!selectedTodo) return null;

  return (
    <RightSidebarPanel mode="sheet" onClose={clearSelection}>
      <TodoSidebar
        todo={selectedTodo}
        onUpdate={onUpdate}
        onDelete={onDelete}
        projects={projects}
      />
    </RightSidebarPanel>
  );
}

export default function TodoListPage({ filters }: TodoListPageProps) {
  const { selectedTodoId, selectTodo, clearSelection } = useUrlTodoSelection();
  // State, not a ref: attaching the element must re-render TodoList so its
  // virtualizer subscribes; a ref attaches after the child's layout effect.
  const [scrollElement, setScrollElement] = useState<HTMLDivElement | null>(
    null,
  );

  // Deep-link fallback: a task opened via ?todoId= may be missing from the
  // loaded (filtered/paginated) list, so fetch it by id to still open the
  // sidebar; `notFoundId` records a confirmed-404 id so we clear instead of refetching.
  const [fetchedTodo, setFetchedTodo] = useState<Todo | null>(null);
  const [notFoundId, setNotFoundId] = useState<string | null>(null);

  // Individual selectors to avoid re-renders from unrelated store changes
  const todos = useTodoStore((state) => state.todos);
  const storeProjects = useTodoStore((state) => state.projects);
  const initialLoading = useTodoStore((state) => state.initialLoading);
  const loadError = useTodoStore((state) => state.error);
  const user = useCurrentUser();

  // useTodoData triggers the initial load for these filters; actions below
  // operate on the same store, which is the single source of truth.
  const { updateTodo, deleteTodo, refresh } = useTodoData({
    filters,
    autoLoad: true,
  });

  const projects = storeProjects;

  // Use refs to store latest callback versions to avoid stale closures
  const updateTodoRef = useRef(updateTodo);
  const deleteTodoRef = useRef(deleteTodo);
  const refreshRef = useRef(refresh);
  const clearSelectionRef = useRef(clearSelection);
  useEffect(() => {
    updateTodoRef.current = updateTodo;
    deleteTodoRef.current = deleteTodo;
    refreshRef.current = refresh;
    clearSelectionRef.current = clearSelection;
  });

  // Stable callbacks that don't change reference
  const handleTodoUpdate = useCallback(
    async (todoId: string, updates: TodoUpdate) => {
      try {
        if (useTodoStore.getState().todos.some((t) => t.id === todoId)) {
          await updateTodoRef.current(todoId, updates);
        } else {
          // Left the shown list (e.g. just completed) but its sidebar is still
          // open, so the store has no row to update: write it by id.
          setFetchedTodo(await todoApi.updateTodo(todoId, updates));
        }
        // The server decides which list a todo belongs on, so reload the one shown.
        if (changesListMembership(updates)) await refreshRef.current();
      } catch (error) {
        console.error("Failed to update todo:", error);
      }
    },
    [],
  );

  const handleTodoDelete = useCallback(async (todoId: string) => {
    try {
      await deleteTodoRef.current(todoId);
    } catch (error) {
      console.error("Failed to delete todo:", error);
    }
    // Always close sidebar after deletion — clearing the selection unmounts
    // the panel, which misses nothing when the deleted todo was the last one
    // in the current filtered view.
    clearSelectionRef.current();
  }, []);

  // Stable click handler
  const handleTodoClick = useCallback(
    (todo: Todo) => {
      selectTodo(todo.id);
    },
    [selectTodo],
  );

  const handlePrefetchWorkflow = useCallback((todoId: string) => {
    useTodoStore.getState().prefetchWorkflowStatus(todoId);
  }, []);

  // Fetch a deep-linked task by id when it isn't in the loaded list.
  useEffect(() => {
    if (!selectedTodoId) return;
    if (todos.some((t) => t.id === selectedTodoId)) return; // already visible
    if (fetchedTodo?.id === selectedTodoId) return; // already fetched
    if (notFoundId === selectedTodoId) return; // already confirmed missing

    let cancelled = false;
    todoApi
      .getTodo(selectedTodoId)
      .then((todo) => {
        if (!cancelled) setFetchedTodo(todo);
      })
      .catch(() => {
        if (!cancelled) setNotFoundId(selectedTodoId);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedTodoId, todos, fetchedTodo, notFoundId]);

  // Show skeleton on initial load only — subsequent filter changes keep stale todos visible
  if (initialLoading) {
    return (
      <div className="flex h-full w-full flex-col">
        <div className="w-full flex-1 overflow-y-auto px-4">
          <TodoListSkeleton />
        </div>
      </div>
    );
  }

  // Fail loud: a failed first load used to render an empty list with no way
  // to recover, which looked like a blank page until the next navigation
  // triggered a refetch.
  if (loadError && todos.length === 0) {
    return (
      <div className="flex h-full w-full flex-col">
        <div className="flex w-full flex-1 flex-col items-center justify-center gap-3 px-4">
          <p className="text-base text-zinc-300">Couldn&apos;t load tasks</p>
          <p className="text-sm text-zinc-500">{loadError}</p>
          <GaiaButton variant="accent-soft" onPress={() => refresh()}>
            Retry
          </GaiaButton>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-full w-full flex-col">
      <SelectedTodoSidebarPanel
        selectedTodoId={selectedTodoId}
        todos={todos}
        fetchedTodo={fetchedTodo}
        notFoundId={notFoundId}
        projects={projects}
        onUpdate={handleTodoUpdate}
        onDelete={handleTodoDelete}
        clearSelection={clearSelection}
      />
      <div
        ref={setScrollElement}
        className="w-full flex-1 overflow-y-auto px-4"
      >
        <TodoList
          todos={todos}
          onTodoUpdate={handleTodoUpdate}
          projects={projects}
          selectedTodoId={selectedTodoId ?? undefined}
          onTodoClick={handleTodoClick}
          onRefresh={refresh}
          onPrefetchWorkflow={handlePrefetchWorkflow}
          scrollElement={scrollElement}
          timezone={user?.timezone ?? undefined}
        />
      </div>
    </div>
  );
}
