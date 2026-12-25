"use client";

import { useContext } from "react";
import { SelectedTask } from "@/features/tasks/components/selectedTask";
import TaskRow from "@/features/tasks/components/TaskRow";
import type { Task } from "@/features/tasks/model/taskModel.types";

export function TaskRows({
  tasks,
  onToggleDone,
  onOpen,
}: {
  tasks: Task[];
  onToggleDone: (task: Task) => void;
  onOpen: (task: Task) => void;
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
        />
      ))}
    </ul>
  );
}
