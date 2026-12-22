"use client";

import {
  FilterHorizontalIcon,
  Flag02Icon,
  Link01Icon,
  News01Icon,
  Notification01Icon,
  NotificationOff01Icon,
  SparklesIcon,
  WebhookIcon,
} from "@icons";

import type { Priority } from "@/types/features/todoTypes";
import { appName } from "../marketplace/appModel";
import { AppIcon } from "./AppIcon";
import { type Choice, PickProperty, Property } from "./Property";
import TaskApps from "./TaskApps";
import { WHEN_ICONS } from "./taskIcons";
import {
  type Delivery,
  deliveriesFor,
  deliveryOf,
  isOnDemand,
  isRepeating,
  type StatusFlag,
  type Task,
  type TaskWhen,
  takesPriority,
  withWhen,
} from "./taskModel";
import { WatchIcon } from "./WatchIcon";
import { WhenPopover } from "./WhenField";
import { briefOn, checkDay } from "./whenModel";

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

const STATUS_FLAG: Record<StatusFlag, string> = {
  action_needed: "Action needed",
  needs_reply: "Needs a reply",
  waiting_for_reply: "Waiting for a reply",
};

function WhenGlyph({ when }: { when: TaskWhen }) {
  if (when.watch) return <WatchIcon source={when.watch.source} size={16} />;
  if (when.app) return <AppIcon id={when.app} size={16} />;
  if (when.webhook) return <WebhookIcon className="size-4" />;
  const Icon = WHEN_ICONS[when.kind];
  return <Icon className="size-4" />;
}

function whenText(task: Task): string {
  const { when } = task;
  if (isOnDemand(task)) return "Only when you ask";
  if (!when.label) return task.assignee === "gaia" ? "Any time" : "Add a date";
  return when.overdue ? `Overdue, ${when.label}` : when.label;
}

function whenColor(when: TaskWhen): string | undefined {
  if (when.overdue) return "text-red-400";
  return when.isToday ? "text-emerald-400" : undefined;
}

/**
 * What a task is set to, one property a row: when, how much it matters, how it
 * reaches you, the apps it uses and where it came from.
 */
export default function TaskFacts({
  task,
  update,
  parent,
  onOpen,
  isWhenOpen,
  onWhenOpenChange,
}: {
  task: Task;
  update: (patch: Partial<Task>) => void;
  /** The task this one is a subtask of. */
  parent?: Task;
  onOpen: (task: Task) => void;
  isWhenOpen: boolean;
  onWhenOpenChange: (isOpen: boolean) => void;
}) {
  const isYours = task.assignee === "you";
  const { when } = task;
  // A to-do with no date has no moment to remind you at.
  const canTell = !isYours || when.kind !== "anytime";
  const deliveries = deliveriesFor(task.assignee, when);
  // One you haven't answered: when it went out, and when the last one comes.
  const again = task.isReminder && task.status && task.nextCheck;
  return (
    <>
      <WhenPopover
        heading="When"
        when={when}
        onChange={(next) => update(withWhen(task, next))}
        forGaia={!isYours}
        isOpen={isWhenOpen}
        onOpenChange={onWhenOpenChange}
      >
        <Property
          label="When"
          icon={<WhenGlyph when={when} />}
          isUnset={!when.label && !isOnDemand(task)}
          color={whenColor(when)}
          after={
            when.condition && (
              <span
                title={`Only when: ${when.condition}`}
                className="flex shrink-0"
              >
                <FilterHorizontalIcon
                  aria-label={`Only when: ${when.condition}`}
                  className="size-3.5 text-zinc-500"
                />
              </span>
            )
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
          text={task.isReminder ? task.status : undefined}
          after={
            again && (
              <span
                title="You haven't ticked it off, so GAIA reminds you once more"
                className="ml-auto shrink-0 text-[13px] font-normal text-zinc-500"
              >
                Again {checkDay(again).replace("today ", "")}
              </span>
            )
          }
          choices={deliveries.map((key) => deliveryChoice(task, key))}
          value={deliveryOf(task)}
          unset="silent"
          onPick={(delivery) => update({ delivery })}
        />
      )}
      {!isYours && <TaskApps task={task} />}
      {task.source && (
        <Property
          label="Source"
          icon={<AppIcon id={task.source.app} size={16} />}
        >
          Open email
        </Property>
      )}
      {task.statusFlags && task.statusFlags.length > 0 && (
        <Property label="Marked" icon={FLAG} color="text-amber-400">
          <span
            title={task.statusFlags.map((item) => STATUS_FLAG[item]).join(", ")}
            className="truncate"
          >
            {task.statusFlags.map((item) => STATUS_FLAG[item]).join(", ")}
          </span>
        </Property>
      )}
      {parent && (
        <Property
          label="Part of"
          prefix="Part of"
          icon={<Link01Icon className="size-4" />}
          onPress={() => onOpen(parent)}
        >
          <span title={parent.title} className="truncate">
            {parent.title}
          </span>
        </Property>
      )}
      {task.origin && (
        <span title={task.origin.why} className="contents">
          <Property
            label="Made by"
            isUnset
            icon={<SparklesIcon className="size-4" />}
          >
            <span className="truncate">
              Set up by GAIA
              {task.origin.app
                ? ` from ${appName(task.origin.app).replace(/^Google /, "")}`
                : ""}
            </span>
          </Property>
        </span>
      )}
    </>
  );
}
