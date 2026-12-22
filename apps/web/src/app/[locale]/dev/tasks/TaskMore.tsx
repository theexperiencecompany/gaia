"use client";

import { Popover, Switch, Tooltip } from "@heroui/react";
import {
  BubbleChatIcon,
  Link01Icon,
  SquareLock01Icon,
  StopCircleIcon,
} from "@icons";
import Image from "next/image";

import { switchVariants } from "@/components/shared/controlVariants";
import { shapeVariants } from "@/components/shared/shape";
import { BOT_PLATFORM_ICONS, BOT_PLATFORM_LABELS } from "@/config/botPlatforms";
import { appName } from "../marketplace/appModel";
import { type Choice, MenuHeading, PickProperty, Property } from "./Property";
import { Section } from "./Section";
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

const CHAT_APPS: Choice<ChatApp | "default">[] = [
  {
    key: "default",
    label: "your default chat",
    inMenu: "Default chat",
    icon: <BubbleChatIcon className="size-4" />,
  },
  ...(["telegram", "whatsapp", "slack", "discord"] as const).map((app) => ({
    key: app,
    label: BOT_PLATFORM_LABELS[app],
    icon: (
      <Image
        src={BOT_PLATFORM_ICONS[app]}
        alt=""
        width={16}
        height={16}
        className="size-4 rounded-[4px]"
      />
    ),
  })),
];

/** The limit as the end of a sentence: "until Feb 22", "after 20 runs"; nothing without one. */
function limitOf({ when, runCount }: Task): string | undefined {
  const count = when.ends?.afterRuns;
  if (count && count > 1)
    return `after ${count} ${when.watch ? "alerts" : "runs"}`;
  const label = when.watch
    ? watchEndsLabel(when)
    : when.ends && endsLabel(when.ends, runCount);
  return label && label.charAt(0).toLowerCase() + label.slice(1);
}

/** When a repeating task or a watch stops by itself. */
function StopsRow({ task, update }: { task: Task; update: Update }) {
  const { when } = task;
  const limit = limitOf(task);
  const goesOn = when.watch ? "Watches" : "Runs";
  return (
    <Popover>
      <Property
        label="Stops"
        prefix={limit && (limit.startsWith("until") ? goesOn : "Stops")}
        isUnset={!limit}
        icon={<StopCircleIcon className="size-4" />}
      >
        <span title={limit} className="truncate">
          {limit ?? "Never stops"}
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
          <MenuHeading>
            {when.watch ? "Stop watching" : "Stop repeating"}
          </MenuHeading>
          <div className="px-2">
            <WhenEnds
              isHeaded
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

/** Whether GAIA may change anything in the apps; the whole row switches it. */
function ReadOnlyRow({ task, update }: { task: Task; update: Update }) {
  const isOn = task.isReadOnly ?? false;
  const names = new Intl.ListFormat("en").format(
    task.integrations.map(appName),
  );
  return (
    <Tooltip delay={300}>
      <Tooltip.Trigger
        render={(props) => (
          <div
            {...props}
            className="-mx-2 rounded-lg transition-colors hover:bg-zinc-800"
          />
        )}
      >
        <Switch
          aria-label="Only read from apps"
          isSelected={isOn}
          onChange={(isReadOnly) => update({ isReadOnly })}
          className="w-full"
        >
          <Switch.Content className="w-full">
            <span className="flex h-8 w-full items-center gap-3 px-2 text-sm font-normal">
              <span className="flex size-5 shrink-0 items-center justify-center text-zinc-500">
                <SquareLock01Icon className="size-4" />
              </span>
              <span className={isOn ? "text-zinc-200" : "text-zinc-500"}>
                Only read from apps
              </span>
              <span className="ml-auto flex">
                <Switch.Control className={smallSwitch.control()}>
                  <Switch.Thumb className={smallSwitch.thumb()} />
                </Switch.Control>
              </span>
            </span>
          </Switch.Content>
        </Switch>
      </Tooltip.Trigger>
      <Tooltip.Content placement="top" className="max-w-64">
        GAIA can look things up in {names} for this task, but can't send, edit
        or delete anything there.
      </Tooltip.Content>
    </Tooltip>
  );
}

/**
 * The settings most tasks never need, behind one line that counts how many are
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
    <div className="pt-3">
      <Section
        title="More"
        after={
          count > 0 && (
            <span
              title={`${count} of these settings in use`}
              className="flex h-5 min-w-5 items-center justify-center rounded-full bg-accent/20 px-1.5 text-xs font-medium tabular-nums text-accent"
            >
              {count}
            </span>
          )
        }
      >
        {canSend && (
          <PickProperty
            label="Send to"
            heading="Send updates to"
            prefix="Sends to"
            choices={CHAT_APPS}
            value={task.channel ?? "default"}
            unset="default"
            onPick={(key) =>
              update({ channel: key === "default" ? undefined : key })
            }
          />
        )}
        {canReadOnly && <ReadOnlyRow task={task} update={update} />}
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
            label={`Open ${other.title}`}
            prefix="Related to"
            icon={<Link01Icon className="size-4" />}
            onPress={() => onOpen(other)}
          >
            <span title={other.title} className="truncate">
              {other.title}
            </span>
          </Property>
        ))}
      </Section>
    </div>
  );
}
