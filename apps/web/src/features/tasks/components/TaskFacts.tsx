"use client";

import {
  FilterHorizontalIcon,
  Flag02Icon,
  Link01Icon,
  LinkSquare02Icon,
  News01Icon,
  Notification01Icon,
  NotificationOff01Icon,
  WebhookIcon,
} from "@icons";
import { useState } from "react";
import { AppIcon } from "@/features/tasks/components/AppIcon";
import {
  type Choice,
  PickProperty,
  Property,
} from "@/features/tasks/components/Property";
import TaskApps from "@/features/tasks/components/TaskApps";
import { WHEN_ICONS } from "@/features/tasks/components/taskIcons";
import { WatchIcon } from "@/features/tasks/components/WatchIcon";
import { WhenPopover } from "@/features/tasks/components/WhenField";
import { useAppName } from "@/features/tasks/hooks/useAppName";
import {
  deliveriesFor,
  deliveryOf,
  isRepeating,
  takesPriority,
} from "@/features/tasks/model/taskModel";
import type {
  Delivery,
  Priority,
  Task,
  TaskWhen,
} from "@/features/tasks/model/taskModel.types";
import { briefOn } from "@/features/tasks/model/whenModel";

const FLAG = <Flag02Icon className="size-4" />;
const BELL = <Notification01Icon className="size-4" />;
const PAPER = <News01Icon className="size-4" />;
const MUTED = <NotificationOff01Icon className="size-4" />;

export const PRIORITIES: Choice<Priority>[] = [
  {
    key: "high",
    label: "High priority",
    inMenu: "High",
    icon: FLAG,
    color: "text-red-400",
  },
  {
    key: "medium",
    label: "Medium priority",
    inMenu: "Medium",
    icon: FLAG,
    color: "text-amber-400",
  },
  {
    key: "low",
    label: "Low priority",
    inMenu: "Low",
    icon: FLAG,
    color: "text-blue-400",
  },
  { key: "none", label: "No priority", inMenu: "None", icon: FLAG },
];

/** How word about a task reaches you, as a sentence that agrees with its date. */
function deliveryChoice(task: Task, key: Delivery): Choice<Delivery> {
  const isGaia = task.assignee === "gaia";
  if (key === "brief") {
    const brief = isGaia
      ? `your ${isRepeating(task.when) ? "daily" : "next"} brief`
      : briefOn(task.when);
    return {
      key,
      label: isGaia ? `Tells you in ${brief}` : `In ${brief}`,
      inMenu: `In ${brief}`,
      icon: PAPER,
    };
  }
  if (key === "now")
    return isGaia
      ? {
          key,
          label: "Tells you right away",
          inMenu: "Right away",
          icon: BELL,
        }
      : { key, label: "Reminds you", inMenu: "When it's due", icon: BELL };
  return isGaia
    ? { key, label: "Runs quietly", inMenu: "Don't tell me", icon: MUTED }
    : { key, label: "No reminder", inMenu: "Don't remind me", icon: MUTED };
}

function WhenGlyph({ when }: { when: TaskWhen }) {
  if (when.watch) return <WatchIcon source={when.watch.source} size={16} />;
  if (when.app) return <AppIcon id={when.app} size={16} />;
  if (when.webhook) return <WebhookIcon className="size-4" />;
  const Icon = WHEN_ICONS[when.kind];
  return <Icon className="size-4" />;
}

function whenText(task: Task): string {
  const { when } = task;
  if (task.isOnDemand) return "Only when you ask";
  if (!when.label) return task.assignee === "gaia" ? "Any time" : "Add a date";
  return when.overdue ? `Overdue, ${when.label}` : when.label;
}

/** The other things that start it, which only its chat can change: "and 2 more". */
function OtherWhens({ others }: { others: TaskWhen[] }) {
  if (others.length === 0) return null;
  return (
    <span
      title={others.map((when) => when.detail ?? when.label).join("\n")}
      className="shrink-0 text-zinc-500"
    >
      and {others.length} more
    </span>
  );
}

function whenColor(when: TaskWhen): string | undefined {
  if (when.overdue) return "text-red-400";
  return when.isToday ? "text-emerald-400" : undefined;
}

/**
 * What a task is set to, one property a row: when, how much it matters, how it
 * reaches you and the apps it uses. Every row opens something.
 */
export default function TaskFacts({
  task,
  update,
  onOpen,
  isWhenOpen,
  onWhenOpenChange,
}: {
  task: Task;
  update: (patch: Partial<Task>) => void;
  onOpen: (task: { id: string }) => void;
  isWhenOpen: boolean;
  onWhenOpenChange: (isOpen: boolean) => void;
}) {
  const isYours = task.assignee === "you";
  const appName = useAppName();
  const [draft, setDraft] = useState<TaskWhen>();
  const { when } = task;
  // Saved when the editor closes: until then a schedule being typed is not one yet.
  const toggleWhen = (isOpen: boolean) => {
    if (!isOpen && draft) update({ when: draft });
    setDraft(undefined);
    onWhenOpenChange(isOpen);
  };
  // A to-do with no date has no moment to remind you at.
  const canTell = !isYours || when.kind !== "anytime";
  const deliveries = deliveriesFor(task.assignee, when);
  return (
    <>
      <WhenPopover
        heading="When"
        when={draft ?? when}
        onChange={setDraft}
        forGaia={!isYours}
        isOpen={isWhenOpen}
        onOpenChange={toggleWhen}
      >
        <Property
          label="When"
          icon={<WhenGlyph when={when} />}
          isUnset={!when.label && !task.isOnDemand}
          color={whenColor(when)}
          after={
            <>
              <OtherWhens others={task.others} />
              {when.condition && (
                <span
                  title={`Only when: ${when.condition}`}
                  className="flex shrink-0"
                >
                  <FilterHorizontalIcon
                    aria-label={`Only when: ${when.condition}`}
                    className="size-3.5 text-zinc-500"
                  />
                </span>
              )}
            </>
          }
        >
          <span title={whenText(task)} className="truncate">
            {whenText(task)}
          </span>
        </Property>
      </WhenPopover>
      {isYours && !task.isReminder && takesPriority(when) && (
        <PickProperty
          label="Priority"
          choices={PRIORITIES}
          value={task.priority}
          unset="none"
          onPick={(priority) => update({ priority })}
        />
      )}
      {canTell && (
        <PickProperty
          label={isYours ? "Reminder" : "Updates"}
          heading={isYours ? "Remind me" : "Tell me"}
          choices={deliveries.map((key) => deliveryChoice(task, key))}
          value={deliveryOf(task)}
          unset="silent"
          onPick={(delivery) => update({ delivery })}
        />
      )}
      {!isYours && <TaskApps task={task} />}
      {task.source && (
        <Property
          label={`Open in ${appName(task.source.app)}`}
          icon={<AppIcon id={task.source.app} size={16} />}
          onPress={() =>
            window.open(task.source?.url, "_blank", "noopener,noreferrer")
          }
          after={
            <LinkSquare02Icon className="ml-auto size-3.5 shrink-0 text-zinc-500" />
          }
        >
          Open in {appName(task.source.app)}
        </Property>
      )}
      {task.parentId && (
        <Property
          label="Part of"
          prefix="Part of"
          icon={<Link01Icon className="size-4" />}
          onPress={() => task.parentId && onOpen({ id: task.parentId })}
        >
          <span title={task.parentTitle} className="truncate">
            {task.parentTitle}
          </span>
        </Property>
      )}
    </>
  );
}
