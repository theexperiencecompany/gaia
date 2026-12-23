"use client";

import { Notification01Icon, WebhookIcon } from "@icons";

import { AppIcon } from "@/features/tasks/components/AppIcon";
import { type ChipTone, MetaChip } from "@/features/tasks/components/MetaChip";
import { WHEN_ICONS } from "@/features/tasks/components/taskIcons";
import { WatchIcon } from "@/features/tasks/components/WatchIcon";
import type { TaskWhen } from "@/features/tasks/model/taskModel.types";

/**
 * When a task is due or runs, always as one chip, on Tasks and on Explore alike.
 * Colour is kept for the two that need you today; an event trigger leads with the
 * app that fires it.
 */
export function WhenChip({
  when,
  isReminder = false,
}: {
  when: TaskWhen;
  /** A reminder rings, so its time carries a bell instead of a calendar. */
  isReminder?: boolean;
}) {
  if (!when.label) return null;
  // A watch shows what it reads and the latest reading: the one number you'd open it for.
  if (when.watch) {
    const reading = when.watch.reading?.value ?? when.label;
    return (
      <MetaChip icon={<WatchIcon source={when.watch.source} size={14} />}>
        {/* A page can read as a whole paragraph; the row is the task's, not the page's. */}
        <span data-full={reading} className="block max-w-40 truncate">
          {reading}
        </span>
      </MetaChip>
    );
  }
  const Icon = isReminder ? Notification01Icon : WHEN_ICONS[when.kind];
  const tone: ChipTone = when.overdue
    ? "danger"
    : when.isToday
      ? "success"
      : when.kind === "schedule"
        ? "info"
        : "default";

  return (
    <MetaChip
      tone={tone}
      icon={
        when.app ? (
          <AppIcon id={when.app} size={14} />
        ) : when.webhook ? (
          <WebhookIcon className="size-3.5" />
        ) : (
          <Icon className="size-3.5" />
        )
      }
    >
      {when.overdue ? `Overdue, ${when.label}` : when.label}
    </MetaChip>
  );
}
