"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { SectionHeading } from "@/features/tasks/components/SectionHeading";
import { useTidyTasks } from "@/features/tasks/hooks/useTidyTasks";
import { closesLine, leftSince } from "@/features/tasks/model/oldTasks";
import type { Task } from "@/features/tasks/model/taskModel.types";

/** More than these are there once you ask for them. */
const SHOWN = 5;

/** What nobody touched for weeks: keep it, close it, or leave it and GAIA closes it. */
export function OldTasks({
  tasks,
  onOpen,
}: {
  tasks: Task[];
  onOpen: (task: Task) => void;
}) {
  const { isBusy, keep, close } = useTidyTasks();
  const [isAll, setIsAll] = useState(false);
  if (tasks.length === 0) return null;
  const shown = isAll ? tasks : tasks.slice(0, SHOWN);
  const left = tasks.length - shown.length;
  return (
    <section aria-labelledby="section-old" className="@container">
      <header className="flex flex-wrap items-end justify-between gap-x-4 gap-y-3 px-2 pb-3">
        <div className="space-y-0.5">
          <SectionHeading
            id="old"
            title="Still want these?"
            count={tasks.length}
          />
          <p className="text-sm leading-5 text-ink-muted">
            {closesLine(tasks)}
          </p>
        </div>
        {tasks.length > 1 && (
          <span className="flex gap-2">
            <GaiaButton
              size="sm"
              variant="quiet"
              tone="body"
              isDisabled={isBusy}
              onPress={() => keep(tasks)}
              className="text-sm"
            >
              Keep all
            </GaiaButton>
            <GaiaButton
              size="sm"
              variant="default-soft"
              isDisabled={isBusy}
              onPress={() => close(tasks)}
              className="text-sm"
            >
              Close all {tasks.length}
            </GaiaButton>
          </span>
        )}
      </header>
      <ul
        className={surfaceVariants({
          tone: "panel",
          pad: "none",
          className: "divide-y divide-line px-4",
        })}
      >
        {shown.map((task) => (
          <li key={task.id} className="flex items-center gap-2 py-2.5">
            <GaiaButton
              variant="text"
              inset="none"
              tone="ink"
              onPress={() => onOpen(task)}
              className="h-8 min-w-0 flex-1 justify-start gap-3 text-sm font-normal"
            >
              <span title={task.title} className="truncate">
                {task.title}
              </span>
              <span className="shrink-0 text-ink-faint @max-md:hidden">
                {leftSince(task)}
              </span>
            </GaiaButton>
            <GaiaButton
              size="sm"
              variant="quiet"
              tone="body"
              isDisabled={isBusy}
              aria-label={`Keep ${task.title}`}
              onPress={() => keep([task])}
              className="text-sm"
            >
              Keep
            </GaiaButton>
            <GaiaButton
              size="sm"
              variant="default-soft"
              isDisabled={isBusy}
              aria-label={`Close ${task.title}`}
              onPress={() => close([task])}
              className="text-sm"
            >
              Close
            </GaiaButton>
          </li>
        ))}
      </ul>
      {left > 0 && (
        <GaiaButton
          size="sm"
          variant="quiet"
          tone="muted"
          onPress={() => setIsAll(true)}
          className="mt-2 text-sm"
        >
          Show the other {left}
        </GaiaButton>
      )}
    </section>
  );
}
