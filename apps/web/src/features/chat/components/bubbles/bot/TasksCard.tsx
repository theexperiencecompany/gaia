"use client";

import type { TaskCardData } from "@shared/api/generated";
import { useMemo } from "react";

import { TaskRows } from "@/features/tasks/components/TaskRows";
import { TASKS_PATH } from "@/features/tasks/constants";
import { useTaskActions } from "@/features/tasks/hooks/useTasks";
import { toTask } from "@/features/tasks/model/toTask";
import { useRouter } from "@/i18n/navigation";

/** The tasks GAIA made, changed or found, as rows of the Tasks page; pressing one opens it there. */
export default function TasksCard({ card }: { card: TaskCardData }) {
  const router = useRouter();
  const { toggleDone } = useTaskActions();
  const tasks = useMemo(
    () => card.tasks.map((task) => toTask(task)),
    [card.tasks],
  );
  if (tasks.length === 0) return null;
  return (
    <div className="mt-3 max-h-[400px] w-full max-w-xl overflow-y-auto rounded-2xl rounded-bl-none bg-zinc-800 p-2">
      <TaskRows
        tasks={tasks}
        onToggleDone={(task) => void toggleDone(task)}
        onOpen={(task) => router.push(`${TASKS_PATH}/${task.id}`)}
      />
    </div>
  );
}
