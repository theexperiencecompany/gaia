"use client";

import { FailedRow } from "@/features/tasks/components/FailedRow";
import TaskRow from "@/features/tasks/components/TaskRow";
import { standsOut } from "@/features/tasks/model/failureModel";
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
      {tasks.map((task) =>
        task.failure && standsOut(task) ? (
          <FailedRow
            key={task.id}
            task={task}
            failure={task.failure}
            onOpen={onOpen}
          />
        ) : (
          <TaskRow
            key={task.id}
            task={task}
            onToggleDone={onToggleDone}
            onOpen={onOpen}
          />
        ),
      )}
    </ul>
  );
}
