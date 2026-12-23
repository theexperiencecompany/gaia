"use client";

import { createContext, useContext } from "react";
import TaskRow from "@/features/tasks/components/TaskRow";
import type { Task } from "@/features/tasks/model/taskModel.types";

/** The id of the task open in the sidebar, so its row can show as selected. */
export const SelectedTask = createContext<string | undefined>(undefined);

export function TaskRows({
  tasks,
  onToggleDone,
  onOpen,
  isNeedFirst = false,
}: {
  tasks: Task[];
  onToggleDone: (task: Task) => void;
  onOpen: (task: Task) => void;
  isNeedFirst?: boolean;
}) {
  const selectedId = useContext(SelectedTask);
  return (
    <ul>
      {tasks.map((task) => (
        <TaskRow
          key={task.id}
          task={task}
          onToggleDone={onToggleDone}
          onOpen={onOpen}
          isSelected={task.id === selectedId}
          isNeedFirst={isNeedFirst}
        />
      ))}
    </ul>
  );
}
