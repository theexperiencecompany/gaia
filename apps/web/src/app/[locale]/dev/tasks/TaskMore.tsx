"use client";

import { Popover, Switch } from "@heroui/react";
import {
  ArrowDown01Icon,
  BubbleChatIcon,
  DiscordIcon,
  Flag02Icon,
  SlackIcon,
  TelegramIcon,
  Tick02Icon,
  WhatsappIcon,
} from "@icons";
import { type ReactNode, useState } from "react";

import { switchVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { cn } from "@/lib/utils";
import type { Priority } from "@/types/features/todoTypes";
import { PropertyRow } from "./PropertyRow";
import {
  type ChatApp,
  isRepeating,
  type Task,
  takesPriority,
} from "./taskModel";
import WhenEnds from "./WhenEnds";
import { watchEndsLabel } from "./watchModel";
import { endsLabel } from "./whenModel";

type Update = (patch: Partial<Task>) => void;

const smallSwitch = switchVariants({ size: "sm" });

const CHAT_APPS: Choice<ChatApp>[] = [
  { key: "telegram", label: "Telegram", icon: <TelegramIcon size={16} /> },
  { key: "whatsapp", label: "WhatsApp", icon: <WhatsappIcon size={16} /> },
  { key: "slack", label: "Slack", icon: <SlackIcon size={16} /> },
  { key: "discord", label: "Discord", icon: <DiscordIcon size={16} /> },
];

const DEFAULT_APP = "My default chat app";

const PRIORITY: { key: Priority; label: string; color: string }[] = [
  { key: "high", label: "High", color: "text-red-500" },
  { key: "medium", label: "Medium", color: "text-yellow-500" },
  { key: "low", label: "Low", color: "text-blue-500" },
  { key: "none", label: "None", color: "text-zinc-600" },
];

interface Choice<Key extends string> {
  key: Key;
  label: string;
  icon: ReactNode;
}

/** A property whose value opens a short list of choices. */
function PickRow<Key extends string>({
  label,
  hint,
  choices,
  value,
  isUnset,
  onPick,
}: {
  label: string;
  hint?: string;
  choices: Choice<Key>[];
  value: Key;
  /** Nothing chosen: the value reads quieter than one you set. */
  isUnset: boolean;
  onPick: (key: Key) => void;
}) {
  const [isOpen, setIsOpen] = useState(false);
  const current = choices.find((choice) => choice.key === value);
  return (
    <PropertyRow label={label} hint={hint}>
      <Popover isOpen={isOpen} onOpenChange={setIsOpen}>
        <GaiaButton
          size="sm"
          variant="property"
          tone={isUnset ? "faint" : "bright"}
          inset="tight"
          aria-label={label}
          className="-ml-2 h-8 min-w-0 flex-1 justify-start gap-1.5 text-sm"
        >
          {current?.icon}
          <span className="truncate">{current?.label}</span>
        </GaiaButton>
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
    </PropertyRow>
  );
}

/** When a repeating task or a watch stops by itself; the value opens the same editor When uses. */
function StopsRow({ task, update }: { task: Task; update: Update }) {
  const { when } = task;
  const label = when.watch
    ? watchEndsLabel(when)
    : when.ends && endsLabel(when.ends, task.runCount);
  return (
    <PropertyRow label="Stops">
      <Popover>
        <GaiaButton
          size="sm"
          variant="property"
          tone={label ? "bright" : "faint"}
          inset="tight"
          aria-label="Stops"
          className="-ml-2 h-8 min-w-0 flex-1 justify-start text-sm tabular-nums"
        >
          {label ?? "Never"}
        </GaiaButton>
        <Popover.Content
          placement="bottom end"
          offset={6}
          className={shapeVariants({
            shape: "xl",
            className: "w-[19rem] outline-none",
          })}
        >
          <div className="p-3 leading-5">
            <WhenEnds
              ends={when.ends}
              unit={when.watch ? "alerts" : "runs"}
              onChange={(ends) => update({ when: { ...when, ends } })}
            />
          </div>
        </Popover.Content>
      </Popover>
    </PropertyRow>
  );
}

/** Which settings a task can have; one that can't apply is never offered. */
function settingsOf(task: Task) {
  const isGaia = task.assignee === "gaia";
  return {
    sendTo: isGaia && task.delivery === "now",
    readOnly: isGaia && task.integrations.length > 0,
    stops: isGaia && (isRepeating(task.when) || task.when.kind === "watch"),
    // A to-do's priority is up with its facts; on GAIA's task it is a detail.
    priority: isGaia && takesPriority(task.when),
  };
}

/** What is set in here, in a few words, so a closed More never hides a fact that matters. */
function summaryOf(task: Task): string {
  const has = settingsOf(task);
  const chat = CHAT_APPS.find((app) => app.key === task.channel);
  const priority = PRIORITY.find((item) => item.key === task.priority);
  return [
    has.readOnly && task.isReadOnly && "Read only",
    has.sendTo && chat?.label,
    has.stops &&
      !task.when.watch &&
      task.when.ends &&
      endsLabel(task.when.ends, task.runCount),
    has.priority && task.priority !== "none" && `${priority?.label} priority`,
  ]
    .filter(Boolean)
    .join(", ");
}

/**
 * The settings most tasks never need, behind one line. Closed, the line says
 * whatever is set; open, each is a row like the ones above it.
 */
export default function TaskMore({
  task,
  update,
  related,
  onOpen,
}: {
  task: Task;
  update: Update;
  related: Task[];
  onOpen: (task: Task) => void;
}) {
  const [isOpen, setIsOpen] = useState(false);
  const has = settingsOf(task);
  if (!Object.values(has).some(Boolean) && related.length === 0) return null;
  const summary = summaryOf(task);
  return (
    <div>
      <GaiaButton
        size="sm"
        variant="quiet"
        tone="faint"
        hoverTone="bright"
        inset="tight"
        aria-expanded={isOpen}
        onPress={() => setIsOpen(!isOpen)}
        className="-mx-2 h-9 w-[calc(100%+1rem)] min-w-0 justify-start gap-0 text-[13px] font-normal"
      >
        <span className="flex w-[6.5rem] shrink-0 items-center gap-1">
          More
          <ArrowDown01Icon
            className={cn(
              "size-3.5 transition-transform duration-200 ease-out motion-reduce:transition-none",
              isOpen && "rotate-180",
            )}
          />
        </span>
        {!isOpen && summary && (
          <span
            title={summary}
            className="min-w-0 truncate text-sm text-zinc-400"
          >
            {summary}
          </span>
        )}
      </GaiaButton>
      {isOpen && (
        <div className="fade-in slide-in-from-top-1 animate-in duration-200 motion-reduce:animate-none">
          {has.sendTo && (
            <PickRow
              label="Send to"
              hint="The chat app the result goes to. Your default one is set in Settings."
              choices={[
                {
                  key: "default",
                  label: DEFAULT_APP,
                  icon: <BubbleChatIcon className="size-4 text-zinc-500" />,
                },
                ...CHAT_APPS,
              ]}
              value={task.channel ?? "default"}
              isUnset={!task.channel}
              onPick={(key) =>
                update({ channel: key === "default" ? undefined : key })
              }
            />
          )}
          {has.readOnly && (
            <PropertyRow
              label="Read only"
              hint="GAIA can look in your apps for this task but can't send, edit or delete anything in them."
            >
              <Switch
                aria-label="Read only"
                isSelected={task.isReadOnly ?? false}
                onChange={(isReadOnly) => update({ isReadOnly })}
              >
                <Switch.Control className={smallSwitch.control()}>
                  <Switch.Thumb className={smallSwitch.thumb()} />
                </Switch.Control>
              </Switch>
            </PropertyRow>
          )}
          {has.stops && <StopsRow task={task} update={update} />}
          {has.priority && (
            <PriorityRow
              value={task.priority}
              onPick={(priority) => update({ priority })}
            />
          )}
          {related.length > 0 && (
            <PropertyRow label="Related">
              <div className="-ml-2 flex min-w-0 flex-1 flex-col">
                {related.map((other) => (
                  <GaiaButton
                    key={other.id}
                    size="sm"
                    variant="property"
                    tone="bright"
                    inset="tight"
                    onPress={() => onOpen(other)}
                    className="h-8 w-full min-w-0 justify-start text-sm"
                  >
                    <span title={other.title} className="truncate">
                      {other.title}
                    </span>
                  </GaiaButton>
                ))}
              </div>
            </PropertyRow>
          )}
        </div>
      )}
    </div>
  );
}

/** How much it matters; up with the facts on a to-do, under More on GAIA's task. */
export function PriorityRow({
  value,
  onPick,
}: {
  value: Priority;
  onPick: (priority: Priority) => void;
}) {
  return (
    <PickRow
      label="Priority"
      choices={PRIORITY.map(({ color, ...item }) => ({
        ...item,
        icon: <Flag02Icon className={cn("size-4", color)} />,
      }))}
      value={value}
      isUnset={value === "none"}
      onPick={onPick}
    />
  );
}
