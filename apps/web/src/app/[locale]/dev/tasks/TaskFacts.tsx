"use client";

import { Popover } from "@heroui/react";
import {
  FilterHorizontalIcon,
  Flag02Icon,
  Link01Icon,
  News01Icon,
  Notification01Icon,
  NotificationOff01Icon,
  SparklesIcon,
  Tick02Icon,
  WebhookIcon,
} from "@icons";
import { createContext, type ReactNode, useContext, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { cn } from "@/lib/utils";
import type { Priority } from "@/types/features/todoTypes";
import { appName } from "../marketplace/appModel";
import { AppIcon } from "./AppIcon";
import TaskApps from "./TaskApps";
import { WHEN_ICONS } from "./taskIcons";
import {
  type Delivery,
  type StatusFlag,
  type Task,
  type TaskWhen,
  takesPriority,
} from "./taskModel";
import { WatchIcon } from "./WatchIcon";
import { WhenPopover } from "./WhenField";

/** Two ways to lay the facts out without naming them: a line each, or a row of pills. */
export type FactLayout = "lines" | "chips";
export const FactLayoutContext = createContext<FactLayout>("lines");

type Tone = "bright" | "muted" | "faint";

/** One fact: its icon says what it is, its words say the value; the label is for hover and screen readers. */
function Fact({
  label,
  icon,
  children,
  tone = "muted",
  after,
  onPress,
}: {
  label: string;
  icon: ReactNode;
  children: ReactNode;
  tone?: Tone;
  after?: ReactNode;
  onPress?: () => void;
}) {
  const layout = useContext(FactLayoutContext);
  const isChip = layout === "chips";
  return (
    <GaiaButton
      size="sm"
      variant={isChip ? "default-soft" : "property"}
      shape={isChip ? "pill" : "default"}
      tone={tone}
      inset="tight"
      aria-label={label}
      onPress={onPress}
      className={
        isChip
          ? "h-8 max-w-full min-w-0 gap-1.5 text-[13px]"
          : "-mx-2 h-9 w-[calc(100%+1rem)] min-w-0 justify-start gap-3 text-sm"
      }
    >
      <span className="flex size-4 shrink-0 items-center justify-center">
        {icon}
      </span>
      <span className="truncate">{children}</span>
      {after}
    </GaiaButton>
  );
}

export interface Choice<Key extends string> {
  key: Key;
  label: string;
  icon: ReactNode;
}

/** A short list of choices under whatever opens it. */
export function Choices<Key extends string>({
  trigger,
  choices,
  value,
  onPick,
}: {
  trigger: ReactNode;
  choices: Choice<Key>[];
  value: Key;
  onPick: (key: Key) => void;
}) {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <Popover isOpen={isOpen} onOpenChange={setIsOpen}>
      {trigger}
      <Popover.Content
        placement="bottom start"
        offset={6}
        className={shapeVariants({
          shape: "md",
          className: "w-56 outline-none",
        })}
      >
        <div className="w-full p-1">
          {choices.map((choice) => (
            <GaiaButton
              key={choice.key}
              size="sm"
              variant="property"
              tone="bright"
              inset="tight"
              onPress={() => {
                onPick(choice.key);
                setIsOpen(false);
              }}
              className="h-8 w-full justify-start gap-2 text-sm"
            >
              {choice.icon}
              {choice.label}
              {choice.key === value && (
                <Tick02Icon className="ml-auto size-4 text-zinc-400" />
              )}
            </GaiaButton>
          ))}
        </div>
      </Popover.Content>
    </Popover>
  );
}

const flag = (color: string) => <Flag02Icon className={cn("size-4", color)} />;

export const PRIORITIES: Choice<Priority>[] = [
  { key: "high", label: "High priority", icon: flag("text-red-500") },
  { key: "medium", label: "Medium priority", icon: flag("text-yellow-500") },
  { key: "low", label: "Low priority", icon: flag("text-blue-500") },
  { key: "none", label: "No priority", icon: flag("text-zinc-600") },
];

const BELL = <Notification01Icon className="size-4" />;
const PAPER = <News01Icon className="size-4" />;
const MUTED = <NotificationOff01Icon className="size-4 text-zinc-600" />;

/** How GAIA's word about a task reaches you, said as what it does. */
const TELLS: Choice<Delivery>[] = [
  { key: "now", label: "Tells you right away", icon: BELL },
  { key: "brief", label: "In your brief", icon: PAPER },
  { key: "silent", label: "Runs quietly", icon: MUTED },
];

const REMINDS: Choice<Delivery>[] = [
  { key: "now", label: "Reminds you", icon: BELL },
  { key: "brief", label: "In your brief", icon: PAPER },
  { key: "silent", label: "No reminder", icon: MUTED },
];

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

/** Overdue is red and today is green; anything else you set is the brightest line here. */
function whenText(when: TaskWhen, forGaia: boolean): ReactNode {
  if (!when.label) return forGaia ? "Any time" : "Add a date";
  if (when.overdue)
    return <span className="text-red-400">Overdue, {when.label}</span>;
  if (when.isToday)
    return <span className="text-emerald-400">{when.label}</span>;
  return when.label;
}

/**
 * What a task is set to, without a heading on any of it: when, how it reaches
 * you, how much it matters, the apps it uses and where it came from.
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
  const layout = useContext(FactLayoutContext);
  const isYours = task.assignee === "you";
  const { when } = task;
  const tells = isYours ? REMINDS : TELLS;
  const tell = tells.find((choice) => choice.key === task.delivery);
  const priority = PRIORITIES.find((choice) => choice.key === task.priority);
  // A to-do with no date has no moment to remind you at.
  const canTell = !task.isReminder && (!isYours || when.kind !== "anytime");
  return (
    <div
      className={
        layout === "chips" ? "flex flex-wrap items-center gap-1.5" : undefined
      }
    >
      <WhenPopover
        when={when}
        onChange={(next) => update({ when: next })}
        forGaia={!isYours}
        isOpen={isWhenOpen}
        onOpenChange={onWhenOpenChange}
      >
        <Fact
          label="When"
          tone={when.label ? "bright" : "faint"}
          icon={task.isReminder ? BELL : <WhenGlyph when={when} />}
          after={
            when.condition && (
              <span title={when.condition} className="flex shrink-0">
                <FilterHorizontalIcon
                  aria-label={`Only when: ${when.condition}`}
                  className="size-3.5 text-zinc-500"
                />
              </span>
            )
          }
        >
          {whenText(when, !isYours)}
        </Fact>
      </WhenPopover>
      {isYours && !task.isReminder && takesPriority(when) && priority && (
        <Choices
          choices={PRIORITIES}
          value={task.priority}
          onPick={(next) => update({ priority: next })}
          trigger={
            <Fact
              label="Priority"
              icon={priority.icon}
              tone={task.priority === "none" ? "faint" : "muted"}
            >
              {priority.label}
            </Fact>
          }
        />
      )}
      {canTell && tell && (
        <Choices
          choices={tells}
          value={task.delivery}
          onPick={(delivery) => update({ delivery })}
          trigger={
            <Fact
              label={isYours ? "Reminder" : "How GAIA tells you"}
              icon={tell.icon}
              tone={task.delivery === "silent" ? "faint" : "muted"}
            >
              {tell.label}
            </Fact>
          }
        />
      )}
      {!isYours && <TaskApps task={task} update={update} layout={layout} />}
      {task.source && (
        <Fact
          label="Open the email"
          icon={<AppIcon id={task.source.app} size={16} />}
        >
          Open email
        </Fact>
      )}
      {task.statusFlags && task.statusFlags.length > 0 && (
        <Fact label="Marked" icon={flag("text-amber-400")}>
          {task.statusFlags.map((item) => STATUS_FLAG[item]).join(", ")}
        </Fact>
      )}
      {parent && (
        <Fact
          label={`Part of ${parent.title}`}
          icon={<Link01Icon className="size-4" />}
          onPress={() => onOpen(parent)}
        >
          {parent.title}
        </Fact>
      )}
      {task.origin && (
        <span title={task.origin.why} className="contents">
          <Fact
            label={task.origin.why}
            tone="faint"
            icon={<SparklesIcon className="size-4" />}
          >
            Set up by GAIA
            {task.origin.app
              ? ` from ${appName(task.origin.app).replace(/^Google /, "")}`
              : ""}
          </Fact>
        </span>
      )}
    </div>
  );
}
