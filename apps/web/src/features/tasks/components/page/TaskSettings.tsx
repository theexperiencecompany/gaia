"use client";

import { ChipRow } from "@/features/tasks/components/ChipRow";
import TaskFacts from "@/features/tasks/components/TaskFacts";
import TaskMore from "@/features/tasks/components/TaskMore";
import type { TaskPageState } from "@/features/tasks/hooks/useTaskPage";

/** How a task is set, under its title: when it runs, how you hear of it, the apps it uses and the rest, as chips on one line. */
export function TaskSettings({
  page: { task, update },
  isWhenOpen,
  onWhenOpen,
  onOpen,
}: {
  page: TaskPageState;
  /** What asks for another start opens the When editor from outside its row. */
  isWhenOpen: boolean;
  onWhenOpen: (isOpen: boolean) => void;
  onOpen: (task: { id: string }) => void;
}) {
  return (
    <section aria-label="Settings">
      <ChipRow>
        <TaskFacts
          task={task}
          update={update}
          onOpen={onOpen}
          isWhenOpen={isWhenOpen}
          onWhenOpenChange={onWhenOpen}
        />
        <TaskMore task={task} update={update} onOpen={onOpen} />
      </ChipRow>
    </section>
  );
}
