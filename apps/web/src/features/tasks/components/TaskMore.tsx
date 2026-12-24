"use client";

import { Popover, Switch, Tooltip } from "@heroui/react";
import {
  Comment01Icon,
  Link01Icon,
  SquareLock01Icon,
  StopCircleIcon,
} from "@icons";
import Image from "next/image";

import { switchVariants } from "@/components/shared/controlVariants";
import { shapeVariants } from "@/components/shared/shape";
import {
  NOTIFICATION_CHANNEL_ICONS,
  NOTIFICATION_CHANNEL_LABELS,
  type NotificationChannel,
} from "@/features/notification/constants";
import {
  type Choice,
  MenuHeading,
  PickProperty,
  Property,
} from "@/features/tasks/components/Property";
import { PRIORITIES } from "@/features/tasks/components/priorities";
import { Section } from "@/features/tasks/components/Section";
import WhenEnds from "@/features/tasks/components/WhenEnds";
import { useSendPlaces } from "@/features/tasks/hooks/useSendPlaces";
import { isRepeating, takesPriority } from "@/features/tasks/model/taskModel";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { watchEndsLabel } from "@/features/tasks/model/watchModel";
import { endsLabel } from "@/features/tasks/model/whenModel";

type Update = (patch: Partial<Task>) => void;

const smallSwitch = switchVariants({ size: "sm" });

/** Where updates go unless the task says otherwise: the user's own notification setting. */
const USUAL = "usual";

const sendChoices = (
  places: NotificationChannel[],
): Choice<NotificationChannel | typeof USUAL>[] => [
  {
    key: USUAL,
    label: "Your usual place",
    icon: <Comment01Icon className="size-4" />,
  },
  ...places.map((place) => ({
    key: place,
    label: NOTIFICATION_CHANNEL_LABELS[place],
    icon: (
      <Image
        src={NOTIFICATION_CHANNEL_ICONS[place]}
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

const NAMES = new Intl.ListFormat("en");

/** Whether GAIA may change anything in the apps; the whole row switches it. */
function ReadOnlyRow({ task, update }: { task: Task; update: Update }) {
  const isOn = task.isReadOnly;
  const names = NAMES.format(task.apps.map((app) => app.name));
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
  onOpen,
}: {
  task: Task;
  update: Update;
  onOpen: (task: { id: string }) => void;
}) {
  const places = useSendPlaces(task.channel);
  const canSend = task.delivery === "now" && places.length > 0;
  const canReadOnly = task.apps.length > 0;
  const canStop = isRepeating(task.when) || task.when.kind === "watch";
  const canPrioritise = takesPriority(task.when);
  if (
    task.assignee === "you" ||
    !(
      canSend ||
      canReadOnly ||
      canStop ||
      canPrioritise ||
      task.related.length > 0
    )
  )
    return null;
  const count = [
    canSend && task.channel,
    canReadOnly && task.isReadOnly,
    canStop && !task.when.watch && task.when.ends,
    canPrioritise && task.priority !== "none",
    task.related.length > 0,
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
            choices={sendChoices(places)}
            value={task.channel ?? USUAL}
            onPick={(key) =>
              update({ channel: key === USUAL ? undefined : key })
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
        {task.related.map((other) => (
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
