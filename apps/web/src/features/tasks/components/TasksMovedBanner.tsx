"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { Cancel01Icon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { TASKS_SINCE } from "@/features/tasks/constants";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { useStoredFlag } from "@/hooks/ui/useStoredFlag";

const DISMISSED_KEY = "tasks:moved-banner-dismissed";

/** Tells people who used Todos or Workflows where they went, until they dismiss it. */
export default function TasksMovedBanner({ tasks }: { tasks: Task[] }) {
  const [isDismissed, dismiss] = useStoredFlag(DISMISSED_KEY);
  const hadThemBefore = tasks.some(
    (task) => Date.parse(task.createdAt) < Date.parse(TASKS_SINCE),
  );
  if (isDismissed || !hadThemBefore) return null;

  return (
    <div
      role="status"
      className={surfaceVariants({
        tone: "panel",
        size: "sm",
        pad: "none",
        className: "flex items-start gap-3 py-2.5 pl-4 pr-2.5",
      })}
    >
      <div className="min-w-0 flex-1 py-1">
        <p className="text-sm font-medium leading-5 text-ink">
          Todos and Workflows are now Tasks
        </p>
        <p className="text-[13px] leading-5 text-ink-muted">
          Everything you had is here. Your to-dos are on your plate; workflows,
          and anything GAIA was tracking, are on GAIA's.
        </p>
      </div>
      <GaiaButton
        isIconOnly
        size="sm"
        variant="quiet"
        tone="faint"
        hoverTone="ink"
        aria-label="Dismiss"
        onPress={dismiss}
        className="size-9 min-w-9"
      >
        <Cancel01Icon className="size-4" />
      </GaiaButton>
    </div>
  );
}
