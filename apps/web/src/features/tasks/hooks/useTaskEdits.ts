"use client";

import type { TaskDetailResponse } from "@shared/api/generated";
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";

import { taskKeys } from "@/features/tasks/api/queryKeys";
import { tasksApi } from "@/features/tasks/api/tasksApi";
import { useKeepTask } from "@/features/tasks/hooks/useTasks";
import {
  type ChecklistChange,
  checklistChanges,
} from "@/features/tasks/model/checklist";
import type {
  ChecklistItem,
  Task,
  TaskWhen,
} from "@/features/tasks/model/taskModel.types";
import { dueOf, fieldsOf, triggerOf } from "@/features/tasks/model/toRequest";
import { toTask } from "@/features/tasks/model/toTask";

/** How long typing has to pause before it is saved. */
const TYPING_PAUSE_MS = 600;

/** Edits made a keystroke at a time, which wait for a pause; the rest are saved at once. */
const TYPED: (keyof Task)[] = ["title", "body", "checklist", "when"];

type Patch = Partial<Task>;

/** A watch is read afresh when it changes, so a new one takes its place. */
const isInPlace = (saved: TaskWhen, next: TaskWhen) =>
  saved.kind === next.kind &&
  saved.kind !== "watch" &&
  Boolean(saved.webhook) === Boolean(next.webhook);

/** Saves a new When: the date on your own to-do, or the trigger behind it, changed in place where it can be. */
async function saveWhen(
  task: Pick<Task, "id" | "assignee" | "when">,
  next: TaskWhen,
): Promise<TaskDetailResponse> {
  const { id, assignee, when: saved } = task;
  const trigger = triggerOf(next, assignee);
  const due = dueOf(next, assignee);
  if (trigger && saved.triggerId && isInPlace(saved, next))
    return tasksApi.replaceTrigger(id, saved.triggerId, trigger);
  // The new one first: a task that waits for something is never left with nothing to wait for.
  if (trigger) await tasksApi.addTrigger(id, trigger);
  const result = await tasksApi.update(id, { due });
  return saved.triggerId ? tasksApi.removeTrigger(id, saved.triggerId) : result;
}

/**
 * Edits to an opened task. Each shows at once and is saved in the order it was made;
 * one the server refuses goes back to what was saved, and the API client says why.
 */
export function useTaskEdits(saved: Task): {
  task: Task;
  update: (patch: Patch) => void;
} {
  const queryClient = useQueryClient();
  const keep = useKeepTask();
  const [draft, setDraft] = useState<Patch>({});
  const waiting = useRef<Patch>({});
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const queue = useRef<Promise<void>>(undefined);
  const opened = useRef(saved);

  // A line typed here keeps the id it was given, so the field under the cursor is never swapped for another.
  const pageIds = useRef(new Map<string, string>());
  const serverIds = useRef(new Map<string, string>());
  const asTyped = useCallback(
    (items: ChecklistItem[]) =>
      items.map((item) => ({
        ...item,
        id: pageIds.current.get(item.id) ?? item.id,
      })),
    [],
  );

  const carryOut = useCallback(
    async (
      taskId: string,
      change: ChecklistChange,
    ): Promise<TaskDetailResponse> => {
      const id = serverIds.current.get(change.id) ?? change.id;
      if (change.kind === "remove")
        return tasksApi.removeChecklistItem(taskId, id);
      if (change.kind === "edit") {
        const { title, completed } = change;
        return tasksApi.editChecklistItem(taskId, id, { title, completed });
      }
      const result = await tasksApi.addChecklistItem(taskId, change.title);
      const added = result.checklist.at(-1);
      if (!added) return result;
      serverIds.current.set(change.id, added.id);
      pageIds.current.set(added.id, change.id);
      const { completed, position } = change;
      return completed || position !== undefined
        ? tasksApi.editChecklistItem(taskId, added.id, { completed, position })
        : result;
    },
    [],
  );

  const save = useCallback(
    async (patch: Patch) => {
      // Read from the cache, not the render: an earlier edit may have been saved since.
      const stored = queryClient.getQueryData<TaskDetailResponse>(
        taskKeys.detail(opened.current.id),
      );
      const task = stored ? toTask(stored) : opened.current;
      const fields = fieldsOf(patch);
      let result: TaskDetailResponse | undefined;
      try {
        if (Object.keys(fields).length > 0)
          result = await tasksApi.update(task.id, fields);
        if (patch.when) result = await saveWhen(task, patch.when);
        if (patch.checklist)
          for (const change of checklistChanges(
            asTyped(task.checklist),
            patch.checklist,
          ))
            result = await carryOut(task.id, change);
        if (result) keep(result);
      } catch {
        // What did go through before the refusal is read back, so the panel shows what is true.
        await queryClient.invalidateQueries({ queryKey: taskKeys.all });
      }
      // Anything typed since is a newer value and stays; a line still being written has not been saved.
      setDraft((current) =>
        Object.fromEntries(
          Object.entries(current).filter(
            ([key, value]) =>
              value !== patch[key as keyof Task] ||
              (key === "checklist" &&
                patch.checklist?.some((item) => !item.title.trim())),
          ),
        ),
      );
    },
    [asTyped, carryOut, keep, queryClient],
  );

  const flush = useCallback(() => {
    clearTimeout(timer.current);
    const patch = waiting.current;
    if (Object.keys(patch).length === 0) return;
    waiting.current = {};
    queue.current = (queue.current ?? Promise.resolve()).then(() =>
      save(patch),
    );
  }, [save]);

  const update = useCallback(
    (patch: Patch) => {
      setDraft((current) => ({ ...current, ...patch }));
      waiting.current = { ...waiting.current, ...patch };
      clearTimeout(timer.current);
      const isTyped = (Object.keys(patch) as (keyof Task)[]).every((key) =>
        TYPED.includes(key),
      );
      if (isTyped) timer.current = setTimeout(flush, TYPING_PAUSE_MS);
      else flush();
    },
    [flush],
  );

  // Closing the panel saves what was still waiting for a pause.
  useEffect(() => flush, [flush]);

  return {
    task: { ...saved, checklist: asTyped(saved.checklist), ...draft },
    update,
  };
}
