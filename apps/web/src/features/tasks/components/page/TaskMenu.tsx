"use client";

import { Dropdown } from "@heroui/react";
import {
  Delete02Icon,
  MoreHorizontalIcon,
  Notification01Icon,
  PauseIcon,
  PlayIcon,
  ReloadIcon,
  Share01Icon,
  StopCircleIcon,
} from "@icons";
import type { ComponentType } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { isRepeating } from "@/features/tasks/model/taskModel";
import type { Task } from "@/features/tasks/model/taskModel.types";

interface MenuActions {
  update: (patch: Partial<Task>) => void;
  resume: () => void;
  reset: () => void;
  remove: () => void;
  togglePublished: () => void;
}

interface MenuAction {
  key: string;
  label: string;
  Icon: ComponentType<{ className?: string }>;
  isDanger?: boolean;
  onPress?: () => void;
}

/** Your own dated to-do with nothing in it that a reminder would hide. */
const canBeReminder = (task: Task) =>
  task.assignee === "you" &&
  !task.isReminder &&
  task.state !== "done" &&
  task.when.kind !== "anytime" &&
  !task.body &&
  task.checklist.length === 0;

/** The "..." menu: Stop for a one-off GAIA task, Pause for a repeating one, Delete for all. */
function taskMenu(
  task: Task,
  { update, resume, reset, remove, togglePublished }: MenuActions,
): MenuAction[] {
  const isGaia = task.assignee === "gaia";
  const isOff = task.state === "paused";
  const repeats = isRepeating(task.when);
  const stop = () => update({ state: "paused" });
  const actions: MenuAction[] = [];
  // Stopping leaves the task where it is; GAIA just stops working on it.
  if (isGaia && !repeats && !task.isOnDemand && task.state !== "done")
    actions.push(
      isOff
        ? { key: "resume", label: "Resume", Icon: PlayIcon, onPress: resume }
        : { key: "stop", label: "Stop", Icon: StopCircleIcon, onPress: stop },
    );
  if (isGaia && repeats && !task.pauseReason)
    actions.push(
      isOff
        ? { key: "resume", label: "Resume", Icon: PlayIcon, onPress: resume }
        : { key: "pause", label: "Pause", Icon: PauseIcon, onPress: stop },
    );
  // One GAIA set up itself is on Explore already, or belongs to nobody else.
  if (isGaia && repeats && !task.isByGaia)
    actions.push({
      key: "publish",
      label: task.isPublished ? "Unpublish" : "Publish to Explore",
      Icon: Share01Icon,
      onPress: togglePublished,
    });
  if (canBeReminder(task))
    actions.push({
      key: "reminder",
      label: "Make it a reminder",
      Icon: Notification01Icon,
      onPress: () => update({ isReminder: true }),
    });
  if (task.isByGaia)
    actions.push({
      key: "reset",
      label: "Reset to how it was",
      Icon: ReloadIcon,
      onPress: reset,
    });
  actions.push({
    key: "delete",
    label: "Delete",
    Icon: Delete02Icon,
    isDanger: true,
    onPress: remove,
  });
  return actions;
}

/** What is seldom done to a task, behind three dots. */
export function TaskMenu({
  task,
  actions,
}: {
  task: Task;
  actions: MenuActions;
}) {
  return (
    <Dropdown>
      <GaiaButton
        isIconOnly
        variant="raised-ghost"
        tone="muted"
        aria-label="Task actions"
        className="size-10 min-w-10"
      >
        <MoreHorizontalIcon className="size-4.5" />
      </GaiaButton>
      <Dropdown.Popover
        placement="top end"
        offset={12}
        className={shapeVariants({ shape: "lg" })}
      >
        <Dropdown.Menu aria-label="Task actions">
          {taskMenu(task, actions).map((action) => (
            <Dropdown.Item
              key={action.key}
              id={action.key}
              textValue={action.label}
              variant={action.isDanger ? "danger" : "default"}
              onAction={action.onPress}
              className="gap-2"
            >
              <action.Icon className="size-4" />
              {action.label}
            </Dropdown.Item>
          ))}
        </Dropdown.Menu>
      </Dropdown.Popover>
    </Dropdown>
  );
}
