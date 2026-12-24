"use client";

import { surfaceVariants } from "@shared/cards/surface";
import type { TaskCardData } from "@shared/api/generated";
import { useRouter } from "next/navigation";
import { useMemo } from "react";
import { TaskRows } from "@/features/tasks/components/TaskRows";
import { TASKS_PATH } from "@/features/tasks/constants";
import { useTaskActions } from "@/features/tasks/hooks/useTasks";
import { toTask } from "@/features/tasks/model/toTask";

/** The tasks GAIA made, changed or found, as rows of the Tasks page; pressing one opens it there. */
export function TasksCard({ card }: { card: TaskCardData }) {
  const router = useRouter();
  const { toggleDone } = useTaskActions();
  const tasks = useMemo(
    () => card.tasks.map((task) => toTask(task)),
    [card.tasks],
  );
  if (tasks.length === 0) return null;
  return (
    <div
        className={surfaceVariants({
          pad: "none",
          className:
            "mt-3 max-h-[400px] w-full max-w-xl overflow-y-auto rounded-bl-none p-2",
        })}
      >
      <TaskRows
        tasks={tasks}
        onToggleDone={(task) => void toggleDone(task)}
        onOpen={(task) => router.push(`${TASKS_PATH}/${task.id}`)}
      />
    </div>
  );
}
