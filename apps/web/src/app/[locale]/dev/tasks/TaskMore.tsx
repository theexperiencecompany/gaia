"use client";

import { Popover, Switch } from "@heroui/react";
import {
  ArrowDown01Icon,
  BubbleChatIcon,
  DiscordIcon,
  SlackIcon,
  TelegramIcon,
  WhatsappIcon,
} from "@icons";
import { type ReactNode, useState } from "react";

import { switchVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { cn } from "@/lib/utils";
import { PropertyRow } from "./PropertyRow";
import { type Choice, Choices, PRIORITIES } from "./TaskFacts";
import TaskIcon from "./TaskIcon";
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

const CHAT_APPS: Choice<ChatApp | "default">[] = [
  {
    key: "default",
    label: "My default chat app",
    icon: <BubbleChatIcon className="size-4 text-zinc-500" />,
  },
  { key: "telegram", label: "Telegram", icon: <TelegramIcon size={16} /> },
  { key: "whatsapp", label: "WhatsApp", icon: <WhatsappIcon size={16} /> },
  { key: "slack", label: "Slack", icon: <SlackIcon size={16} /> },
  { key: "discord", label: "Discord", icon: <DiscordIcon size={16} /> },
];

/** The value on a row in here: what opens its choices. */
function Value({
  label,
  isUnset,
  children,
}: {
  label: string;
  /** Nothing chosen: it reads quieter than one you set. */
  isUnset: boolean;
  children: ReactNode;
}) {
  return (
    <GaiaButton
      size="sm"
      variant="property"
      tone={isUnset ? "faint" : "bright"}
      inset="tight"
      aria-label={label}
      className="-ml-2 h-8 min-w-0 flex-1 justify-start gap-1.5 text-sm tabular-nums"
    >
      {children}
    </GaiaButton>
  );
}

function PickRow<Key extends string>({
  label,
  hint,
  choices,
  value,
  unset,
  onPick,
}: {
  label: string;
  hint?: string;
  choices: Choice<Key>[];
  value: Key;
  /** The choice that means nothing was chosen. */
  unset: Key;
  onPick: (key: Key) => void;
}) {
  const current = choices.find((choice) => choice.key === value);
  return (
    <PropertyRow label={label} hint={hint}>
      <Choices
        choices={choices}
        value={value}
        onPick={onPick}
        trigger={
          <Value label={label} isUnset={value === unset}>
            {current?.icon}
            <span className="truncate">{current?.label}</span>
          </Value>
        }
      />
    </PropertyRow>
  );
}

/** When a repeating task or a watch stops by itself. */
function StopsRow({ task, update }: { task: Task; update: Update }) {
  const { when } = task;
  const label = when.watch
    ? watchEndsLabel(when)
    : when.ends && endsLabel(when.ends, task.runCount);
  return (
    <PropertyRow label="Stops">
      <Popover>
        <Value label="Stops" isUnset={!label}>
          {label ?? "Never"}
        </Value>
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

/**
 * The settings most tasks never need, behind one button that counts how many are
 * set. Only GAIA's tasks have any; one that can't apply is never offered.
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
  if (task.assignee === "you") return null;
  const canSend = task.delivery === "now";
  const canReadOnly = task.integrations.length > 0;
  const canStop = isRepeating(task.when) || task.when.kind === "watch";
  const canPrioritise = takesPriority(task.when);
  const count = [
    canSend && task.channel,
    canReadOnly && task.isReadOnly,
    canStop && !task.when.watch && task.when.ends,
    canPrioritise && task.priority !== "none",
    related.length > 0,
  ].filter(Boolean).length;
  return (
    <div
      className={cn(
        "rounded-xl bg-white/[0.04] transition-colors duration-200",
        isOpen && "bg-white/[0.03]",
      )}
    >
      <GaiaButton
        size="sm"
        variant="row"
        shape="md"
        tone="dim"
        hoverTone="bright"
        aria-expanded={isOpen}
        onPress={() => setIsOpen(!isOpen)}
        className="h-10 w-full min-w-0 justify-start gap-2 text-sm"
      >
        More
        {count > 0 && (
          <span
            title={`${count} set`}
            className="flex h-5 min-w-5 items-center justify-center rounded-full bg-accent/20 px-1.5 text-xs font-medium tabular-nums text-accent"
          >
            {count}
          </span>
        )}
        <ArrowDown01Icon
          className={cn(
            "ml-auto size-4 text-zinc-500 transition-transform duration-200 ease-out motion-reduce:transition-none",
            isOpen && "rotate-180",
          )}
        />
      </GaiaButton>
      {isOpen && (
        <div className="fade-in animate-in px-3 pb-2 duration-200 motion-reduce:animate-none">
          {canSend && (
            <PickRow
              label="Send to"
              choices={CHAT_APPS}
              value={task.channel ?? "default"}
              unset="default"
              onPick={(key) =>
                update({ channel: key === "default" ? undefined : key })
              }
            />
          )}
          {canReadOnly && (
            <PropertyRow
              label="Read only"
              hint="GAIA can look in your apps for this task but can't send, edit or delete anything in them."
            >
              <Switch
                aria-label="Read only"
                isSelected={task.isReadOnly ?? false}
                onChange={(isReadOnly) => update({ isReadOnly })}
              >
                <Switch.Content>
                  <Switch.Control className={smallSwitch.control()}>
                    <Switch.Thumb className={smallSwitch.thumb()} />
                  </Switch.Control>
                </Switch.Content>
              </Switch>
            </PropertyRow>
          )}
          {canStop && <StopsRow task={task} update={update} />}
          {canPrioritise && (
            <PickRow
              label="Priority"
              choices={PRIORITIES}
              value={task.priority}
              unset="none"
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
          <PropertyRow label="Icon">
            <TaskIcon icon={task.icon} onChange={(icon) => update({ icon })} />
          </PropertyRow>
        </div>
      )}
    </div>
  );
}
