"use client";

import { Popover, Switch } from "@heroui/react";
import {
  ArrowDown01Icon,
  BubbleChatIcon,
  DiscordIcon,
  Link01Icon,
  SlackIcon,
  StopCircleIcon,
  TelegramIcon,
  ViewIcon,
  WhatsappIcon,
} from "@icons";
import { useContext, useState } from "react";

import { switchVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { cn } from "@/lib/utils";
import {
  type Choice,
  MenuHeading,
  PickProperty,
  Property,
  PropertyNamesContext,
  StaticProperty,
} from "./Property";
import { PRIORITIES } from "./TaskFacts";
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

const lowerCase = (word: string) => word.toLowerCase();

const CHAT_APPS: Choice<ChatApp | "default">[] = [
  {
    key: "default",
    label: "your default chat",
    short: "Default chat",
    icon: <BubbleChatIcon className="size-4" />,
  },
  { key: "telegram", label: "Telegram", icon: <TelegramIcon size={16} /> },
  { key: "whatsapp", label: "WhatsApp", icon: <WhatsappIcon size={16} /> },
  { key: "slack", label: "Slack", icon: <SlackIcon size={16} /> },
  { key: "discord", label: "Discord", icon: <DiscordIcon size={16} /> },
];

/** When a repeating task or a watch stops by itself. */
function StopsRow({ task, update }: { task: Task; update: Update }) {
  const { when } = task;
  const hasNames = useContext(PropertyNamesContext) === "shown";
  const label = when.watch
    ? watchEndsLabel(when)
    : when.ends && endsLabel(when.ends, task.runCount);
  const text = label ?? "Never";
  return (
    <Popover>
      <Property
        label="Stops"
        prefix="Stops"
        isUnset={!label}
        icon={<StopCircleIcon className="size-4" />}
      >
        <span className="truncate">
          {hasNames ? text : text.replace(/^(Until|After|Never)/, lowerCase)}
        </span>
      </Property>
      <Popover.Content
        placement="bottom start"
        offset={4}
        className={shapeVariants({
          shape: "xl",
          className: "w-[19rem] outline-none",
        })}
      >
        <div className="p-1 pb-3 leading-5">
          <MenuHeading>Stops</MenuHeading>
          <div className="px-2">
            <WhenEnds
              ends={when.ends}
              unit={when.watch ? "alerts" : "runs"}
              onChange={(ends) => update({ when: { ...when, ends } })}
            />
          </div>
        </div>
      </Popover.Content>
    </Popover>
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
  const canSend = task.delivery === "now";
  const canReadOnly = task.integrations.length > 0;
  const canStop = isRepeating(task.when) || task.when.kind === "watch";
  const canPrioritise = takesPriority(task.when);
  if (
    task.assignee === "you" ||
    !(canSend || canReadOnly || canStop || canPrioritise || related.length > 0)
  )
    return null;
  const count = [
    canSend && task.channel,
    canReadOnly && task.isReadOnly,
    canStop && !task.when.watch && task.when.ends,
    canPrioritise && task.priority !== "none",
    related.length > 0,
  ].filter(Boolean).length;
  return (
    <div className="pt-2">
      <GaiaButton
        size="sm"
        variant="default-soft"
        shape="md"
        inset="tight"
        tone="dim"
        hoverTone="bright"
        aria-expanded={isOpen}
        onPress={() => setIsOpen(!isOpen)}
        className="-mx-2 h-9 w-[calc(100%+1rem)] min-w-0 justify-start gap-3 text-sm"
      >
        <span className="flex size-5 shrink-0 items-center justify-center">
          <ArrowDown01Icon
            className={cn(
              "size-4 text-zinc-500 transition-transform duration-200 ease-out motion-reduce:transition-none",
              !isOpen && "-rotate-90",
            )}
          />
        </span>
        More
        {count > 0 && (
          <span
            title={`${count} set`}
            className="ml-auto flex h-5 min-w-5 items-center justify-center rounded-full bg-accent/20 px-1.5 text-xs font-medium tabular-nums text-accent"
          >
            {count}
          </span>
        )}
      </GaiaButton>
      {isOpen && (
        <div className="fade-in animate-in pt-1 duration-200 motion-reduce:animate-none">
          {canSend && (
            <PickProperty
              label="Send to"
              prefix="Sends to"
              choices={CHAT_APPS}
              value={task.channel ?? "default"}
              unset="default"
              onPick={(key) =>
                update({ channel: key === "default" ? undefined : key })
              }
            />
          )}
          {canReadOnly && (
            <StaticProperty
              label="Access"
              icon={<ViewIcon className="size-4" />}
              isUnset={!task.isReadOnly}
              after={
                <Switch
                  aria-label="Read only"
                  isSelected={task.isReadOnly ?? false}
                  onChange={(isReadOnly) => update({ isReadOnly })}
                  className="ml-auto"
                >
                  <Switch.Content>
                    <Switch.Control className={smallSwitch.control()}>
                      <Switch.Thumb className={smallSwitch.thumb()} />
                    </Switch.Control>
                  </Switch.Content>
                </Switch>
              }
            >
              <span title="GAIA can look in your apps for this task but can't send, edit or delete anything in them.">
                Read only
              </span>
            </StaticProperty>
          )}
          {canStop && <StopsRow task={task} update={update} />}
          {canPrioritise && (
            <PickProperty
              label="Priority"
              choices={PRIORITIES}
              value={task.priority}
              unset="none"
              onPick={(priority) => update({ priority })}
            />
          )}
          {related.map((other) => (
            <Property
              key={other.id}
              label="Related"
              icon={<Link01Icon className="size-4" />}
              onPress={() => onOpen(other)}
            >
              <span title={other.title} className="truncate">
                {other.title}
              </span>
            </Property>
          ))}
        </div>
      )}
    </div>
  );
}
