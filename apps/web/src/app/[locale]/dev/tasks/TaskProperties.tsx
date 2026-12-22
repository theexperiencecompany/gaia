"use client";

import type { ReactNode } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { appName } from "../marketplace/appModel";
import { AppIcon } from "./AppIcon";
import { PropertyRow } from "./PropertyRow";
import Segmented from "./Segmented";
import { statusLine, waitingOf } from "./statusModel";
import TaskApps from "./TaskApps";
import { TaskIconTile } from "./TaskIconTile";
import TaskMore, { PriorityRow } from "./TaskMore";
import {
  type Delivery,
  isRepeating,
  type StatusFlag,
  type Task,
  takesPriority,
} from "./taskModel";
import WhenField from "./WhenField";
import { ago } from "./watchModel";

type Update = (patch: Partial<Task>) => void;

/** Where GAIA's word about a task goes: straight to you, into the morning brief, or nowhere. */
export const DELIVERY_OPTIONS: { key: Delivery; label: string }[] = [
  { key: "now", label: "Now" },
  { key: "brief", label: "Brief" },
  { key: "silent", label: "Off" },
];

const STATUS_FLAG: Record<StatusFlag, string> = {
  action_needed: "Action needed",
  needs_reply: "Needs a reply",
  waiting_for_reply: "Waiting for a reply",
};

/** Why GAIA paused it, where nothing else in the panel says so. */
const PAUSED: Partial<Record<NonNullable<Task["pauseReason"]>, string>> = {
  trigger_retired: "The trigger it listened to was retired.",
  user_dormant: "You were away. It starts again now you're back.",
  subscription_lapsed: "Your plan ended. It starts again when you renew.",
};

/** A plain value that is read, not edited: one or two lines on the row. */
function ReadRow({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <PropertyRow label={label} hint={hint}>
      <span className="flex min-w-0 items-start gap-1.5 py-2 text-sm leading-5 text-zinc-200">
        {children}
      </span>
    </PropertyRow>
  );
}

/** The facts about a task, one per row; click a value to change it. */
export default function TaskProperties({
  task,
  update,
  parent,
  related,
  onOpen,
  isWhenOpen,
  onWhenOpenChange,
}: {
  task: Task;
  update: Update;
  /** The task this one is a subtask of. */
  parent?: Task;
  /** The tasks this one refers to. */
  related: Task[];
  onOpen: (task: Task) => void;
  /** Whether the When editor is open, so the panel can open it from a watch's fix. */
  isWhenOpen: boolean;
  onWhenOpenChange: (isOpen: boolean) => void;
}) {
  const isYours = task.assignee === "you";
  // A stopped task says so above its properties, and a question says it in the ask.
  const status =
    !isYours && !isRepeating(task.when) && task.state !== "paused"
      ? statusLine(task)
      : undefined;
  const lastReceived = task.when.webhook?.lastReceived;
  const waiting = isYours ? undefined : waitingOf(task);
  const whenField = (
    <WhenField
      when={task.when}
      onChange={(when) => update({ when })}
      forGaia={!isYours}
      runCount={task.runCount}
      hidesEnds
      isOpen={isWhenOpen}
      onOpenChange={onWhenOpenChange}
    />
  );
  // A reminder is only its words and its time.
  if (task.isReminder)
    return (
      <div>
        {task.status && <ReadRow label="Status">{task.status}</ReadRow>}
        {whenField}
      </div>
    );
  return (
    <div>
      {task.origin && (
        <ReadRow label="Set up by" hint={task.origin.why}>
          {task.origin.app ? (
            <>
              <span className="flex h-5 shrink-0 items-center">
                <AppIcon id={task.origin.app} size={15} />
              </span>
              {/* "Calendar", not "Google Calendar": the logo already says whose it is. */}
              GAIA, from {appName(task.origin.app).replace(/^Google /, "")}
            </>
          ) : (
            "GAIA"
          )}
        </ReadRow>
      )}
      {parent && (
        <PropertyRow label="Part of">
          <GaiaButton
            size="sm"
            variant="property"
            tone="bright"
            inset="tight"
            onPress={() => onOpen(parent)}
            className="-ml-2 h-8 min-w-0 gap-2 text-sm"
          >
            {parent.assignee === "gaia" && (
              <TaskIconTile icon={parent.icon} size={18} />
            )}
            <span className="truncate">{parent.title}</span>
          </GaiaButton>
        </PropertyRow>
      )}
      {task.statusFlags && task.statusFlags.length > 0 && (
        <ReadRow label="Marked">
          {task.statusFlags.map((flag) => STATUS_FLAG[flag]).join(", ")}
        </ReadRow>
      )}
      {task.pauseReason && PAUSED[task.pauseReason] && (
        <ReadRow label="Paused">{PAUSED[task.pauseReason]}</ReadRow>
      )}
      {status && (
        <ReadRow label="Status">
          <span className="line-clamp-3">{status}</span>
        </ReadRow>
      )}
      {whenField}
      {waiting && (
        <PropertyRow label={waiting.label}>
          <span className="min-w-0 py-2 text-sm leading-5 text-zinc-200">
            {waiting.value}
            {waiting.check && (
              <span className="block text-[13px] text-zinc-500">
                {waiting.check}
              </span>
            )}
          </span>
        </PropertyRow>
      )}
      {lastReceived && (
        <ReadRow label="Last received">{ago(lastReceived)}</ReadRow>
      )}
      {isYours && takesPriority(task.when) && (
        <PriorityRow
          value={task.priority}
          onPick={(priority) => update({ priority })}
        />
      )}
      {!isYours && <TaskApps task={task} update={update} />}
      <PropertyRow
        label={isYours ? "Remind me" : "Tell me"}
        hint={
          isYours
            ? "Now: GAIA reminds you before it's due, in the app and wherever you talk to it. Brief: it's in your morning brief instead. Off: no reminder."
            : "Now: GAIA tells you when it's done, in the app and wherever you talk to it. Brief: the result waits for your morning brief. Off: it runs without a word."
        }
      >
        <Segmented
          label={isYours ? "Remind me" : "Tell me"}
          options={DELIVERY_OPTIONS}
          value={task.delivery}
          onChange={(delivery) => update({ delivery })}
        />
      </PropertyRow>
      {task.source && (
        <PropertyRow label="From">
          <GaiaButton
            size="sm"
            variant="property"
            tone="bright"
            inset="tight"
            className="-ml-2 h-8 min-w-0 gap-1.5 text-sm"
          >
            <AppIcon id={task.source.app} size={15} />
            Open email
          </GaiaButton>
        </PropertyRow>
      )}
      <TaskMore task={task} update={update} related={related} onOpen={onOpen} />
    </div>
  );
}
