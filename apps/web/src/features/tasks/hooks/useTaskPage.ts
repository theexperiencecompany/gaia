"use client";

import { useState } from "react";

import { tasksApi } from "@/features/tasks/api/tasksApi";
import { useTaskChat } from "@/features/tasks/hooks/useTaskChat";
import { useTaskEdits } from "@/features/tasks/hooks/useTaskEdits";
import { useTaskActions } from "@/features/tasks/hooks/useTasks";
import { isRepeating } from "@/features/tasks/model/taskModel";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { toast } from "@/lib/toast";

/** Puts a task on Explore for others to copy, or takes it off. */
async function switchPublished(task: Task) {
  if (task.isPublished) {
    await tasksApi.unpublish(task.id);
    toast.info("Unpublished", {
      description: "Tasks people already made from it keep working.",
    });
    return;
  }
  await tasksApi.publish(task.id);
  toast.success("Published to Explore", {
    description: "People can find it and make their own copy.",
  });
}

/** A task open on its page: how it reads with your edits in it, and everything you can do to it there. */
export function useTaskPage(saved: Task, onDeleted: () => void) {
  const { task, update } = useTaskEdits(saved);
  const { toggleDone, remove, refresh, keep } = useTaskActions();
  const openChat = useTaskChat();
  const [isBusy, setIsBusy] = useState(false);

  /** Does one thing at a time; the API client says why when it can't. */
  const act = async (action: () => Promise<unknown>) => {
    if (isBusy) return;
    setIsBusy(true);
    try {
      await action();
    } catch {
      await refresh();
    } finally {
      setIsBusy(false);
    }
  };

  return {
    task,
    isBusy,
    update,
    toggleDone,
    resume: () =>
      update({ state: isRepeating(task.when) ? "standing" : "running" }),
    run: () => void act(async () => keep(await tasksApi.run(task.id))),
    reset: () => void act(async () => keep(await tasksApi.reset(task.id))),
    ask: (text?: string) => void act(() => openChat(task, text)),
    remove: () =>
      void act(async () => {
        await remove(task);
        onDeleted();
      }),
    togglePublished: () =>
      void act(async () => {
        await switchPublished(task);
        await refresh();
      }),
    /** GAIA's offer on a to-do becomes a task GAIA owns, filed under the to-do. */
    acceptOffer: (offer: string) =>
      void act(async () => {
        await tasksApi.create({
          title: offer,
          assignee: "gaia",
          parent_id: task.id,
          starts_now: true,
        });
        update({ offer: undefined });
        await refresh();
      }),
  };
}

export type TaskPageState = ReturnType<typeof useTaskPage>;
