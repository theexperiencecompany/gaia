"use client";

import { useEffect } from "react";

import type { AskPlace } from "@/features/tasks/components/asks/AskFrame";
import { AskPage } from "@/features/tasks/components/asks/AskPage";
import { QuickRepliesPage } from "@/features/tasks/components/asks/QuickRepliesPage";
import { TaskPage } from "@/features/tasks/components/page/TaskPage";
import type { useOpenAsk } from "@/features/tasks/hooks/useOpenAsk";
import { useSteadyHand } from "@/features/tasks/hooks/useSteadyHand";
import { useTask } from "@/features/tasks/hooks/useTasks";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { toast } from "@/lib/toast";

/** The task open on its page, which may be one the list doesn't hold. */
function OpenedTask({
  id,
  row,
  place,
  onOpen,
  onClose,
}: {
  id: string;
  row?: Task;
  place: AskPlace;
  onOpen: (task: { id: string }) => void;
  onClose: () => void;
}) {
  const { task, error } = useTask(id, row);
  const isMissing = error !== null && !task;
  useEffect(() => {
    if (!isMissing) return;
    toast.error("That task doesn't exist any more");
    onClose();
  }, [isMissing, onClose]);
  if (!task) return null;
  return (
    <TaskPage saved={task} place={place} onOpen={onOpen} onClose={onClose} />
  );
}

/** The page over the list, when one is open: an ask, the short replies together, or a task that asks nothing. */
export function OpenedPage({
  ask,
  quick,
  taskId,
  tasks,
  askPlace,
  taskPlace,
  onOpen,
  onClose,
}: Pick<ReturnType<typeof useOpenAsk>, "ask" | "quick"> & {
  /** Set when what is open asks nothing. */
  taskId?: string | null;
  tasks: Task[];
  askPlace: AskPlace;
  taskPlace: () => AskPlace;
  onOpen: (task: { id: string }) => void;
  onClose: () => void;
}) {
  const hand = useSteadyHand();
  if (ask)
    return (
      <AskPage
        key={`${ask.task.id}:${ask.since}`}
        task={ask.task}
        endedAt={ask.endedAt}
        place={askPlace}
        hand={hand}
        onClose={onClose}
        onOpen={onOpen}
      />
    );
  if (quick)
    return (
      <QuickRepliesPage
        item={quick}
        place={askPlace}
        hand={hand}
        onClose={onClose}
      />
    );
  if (!taskId) return null;
  return (
    <OpenedTask
      key={taskId}
      id={taskId}
      row={tasks.find((task) => task.id === taskId)}
      place={taskPlace()}
      onOpen={onOpen}
      onClose={onClose}
    />
  );
}
