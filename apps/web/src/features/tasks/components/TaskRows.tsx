"use client";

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
  return (
    <ul>
      {tasks.map((task) => (
        <TaskRow
          key={task.id}
          task={task}
          onToggleDone={onToggleDone}
          onOpen={onOpen}
        />
      ))}
    </ul>
  );
}
