"use client";

import { surfaceVariants } from "@shared/cards/surface";

import { GaiaButton } from "@/components/shared/GaiaButton";
import TaskFacts from "@/features/tasks/components/TaskFacts";
import TaskMore from "@/features/tasks/components/TaskMore";
import type { TaskPageState } from "@/features/tasks/hooks/useTaskPage";

/** How a task is set: when it runs, how you hear of it, the apps it uses. */
export function TaskSettings({
  page: { task, isBusy, update, reset },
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
    <section
      aria-label="Settings"
      className={surfaceVariants({ tone: "panel" })}
    >
      <TaskFacts
        task={task}
        update={update}
        onOpen={onOpen}
        isWhenOpen={isWhenOpen}
        onWhenOpenChange={onWhenOpen}
      />
      <TaskMore task={task} update={update} onOpen={onOpen} />
      {task.isByGaia && (
        <GaiaButton
          size="sm"
          variant="text"
          inset="none"
          tone="muted"
          hoverTone="ink"
          isDisabled={isBusy}
          onPress={reset}
          className="mt-2 h-7 min-w-0 text-sm"
        >
          Reset to how it was
        </GaiaButton>
      )}
    </section>
  );
}
