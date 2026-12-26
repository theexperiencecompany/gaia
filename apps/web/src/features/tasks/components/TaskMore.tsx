"use client";

import { Popover, Tooltip } from "@heroui/react";
import {
  Comment01Icon,
  Link01Icon,
  SquareLock01Icon,
  StopCircleIcon,
} from "@icons";
import Image from "next/image";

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
import WhenEnds from "@/features/tasks/components/WhenEnds";
import { useSendPlaces } from "@/features/tasks/hooks/useSendPlaces";
import { isRepeating, takesPriority } from "@/features/tasks/model/taskModel";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { watchEndsLabel } from "@/features/tasks/model/watchModel";
import { endsLabel } from "@/features/tasks/model/whenModel";

type Update = (patch: Partial<Task>) => void;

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
        className="size-4 rounded-sm"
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
        className={shapeVariants({ shape: "xl", className: "w-[19rem]" })}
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

/** Whether GAIA may change anything in the apps; pressing it switches. */
function ReadOnlyChip({ task, update }: { task: Task; update: Update }) {
  const isOn = task.isReadOnly;
  const names = NAMES.format(task.apps.map((app) => app.name));
  return (
    <Tooltip delay={300}>
      <Tooltip.Trigger>
        <Property
          label="Only read from apps"
          icon={<SquareLock01Icon className="size-4" />}
          isUnset={!isOn}
          onPress={() => update({ isReadOnly: !isOn })}
        >
          {isOn ? "Only reads from apps" : "Can change things in apps"}
        </Property>
      </Tooltip.Trigger>
      <Tooltip.Content placement="top" className="max-w-64">
        {isOn
          ? `GAIA can look things up in ${names} for this task, but can't send, edit or delete anything there.`
          : `GAIA can also send, edit and delete in ${names} for this task, and asks you first where it matters.`}
      </Tooltip.Content>
    </Tooltip>
  );
}

/** The settings most tasks never need, after the others: only GAIA's tasks have any, and one that can't apply is never offered. */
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
  if (task.assignee === "you") return null;
  return (
    <>
      {canSend && (
        <PickProperty
          label="Send to"
          heading="Send updates to"
          prefix="Sends to"
          choices={sendChoices(places)}
          value={task.channel ?? USUAL}
          onPick={(key) => update({ channel: key === USUAL ? undefined : key })}
        />
      )}
      {canReadOnly && <ReadOnlyChip task={task} update={update} />}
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
    </>
  );
}
