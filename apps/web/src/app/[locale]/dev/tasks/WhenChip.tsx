"use client";

import { Notification01Icon, WebhookIcon } from "@icons";

import { AppIcon } from "./AppIcon";
import { type ChipTone, MetaChip } from "./MetaChip";
import { WHEN_ICONS } from "./taskIcons";
import type { TaskWhen } from "./taskModel";
import { WatchIcon } from "./WatchIcon";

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
  if (when.watch)
    return (
      <MetaChip icon={<WatchIcon source={when.watch.source} size={14} />}>
        {when.watch.reading?.value ?? when.label}
      </MetaChip>
    );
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
