"use client";

import { ArrowLeft01Icon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { TaskGlyph } from "./TaskGlyph";
import type { Task } from "./taskModel";
import { WhenChip } from "./WhenChip";

/** A task sent along with a message: enough to know which one, and a press opens it. */
function TaskCard({ task, onOpen }: { task: Task; onOpen: () => void }) {
  return (
    <GaiaButton
      variant="default-soft"
      shape="xl"
      inset="none"
      aria-label={`Open ${task.title}`}
      onPress={onOpen}
      className="h-auto w-80 max-w-full min-w-0 items-start justify-start gap-3 p-3 text-left font-normal"
    >
      {task.assignee === "gaia" && <TaskGlyph task={task} />}
      <span className="flex min-w-0 flex-1 flex-col items-start gap-1.5">
        <span className="w-full whitespace-normal text-sm leading-5 text-zinc-100 wrap-anywhere">
          {task.title}
        </span>
        <WhenChip when={task.when} isReminder={task.isReminder} />
      </span>
    </GaiaButton>
  );
}

/** What you asked about a task, in the task's chat: the task as a card, then your words. */
export function TaskChat({
  task,
  messages,
  onOpen,
  onBack,
}: {
  task: Task;
  messages: string[];
  onOpen: () => void;
  onBack: () => void;
}) {
  return (
    <div className="mx-auto flex w-full max-w-[46rem] flex-col gap-6 px-5 pt-16 pb-32">
      <GaiaButton
        size="sm"
        variant="quiet"
        tone="muted"
        hoverTone="bright"
        onPress={onBack}
        className="-ml-2 self-start text-[13px]"
      >
        <ArrowLeft01Icon className="size-4" />
        Tasks
      </GaiaButton>
      <div className="flex flex-col items-end gap-2">
        <TaskCard task={task} onOpen={onOpen} />
        {messages.map((text, at) => (
          <p
            // biome-ignore lint/suspicious/noArrayIndexKey: messages are only ever added at the end
            key={at}
            className="imessage-bubble imessage-from-me max-w-[80%] text-[15px]"
          >
            {text}
          </p>
        ))}
      </div>
      <p className="text-[13px] text-zinc-500">
        GAIA answers here. This demo has no backend, so nothing replies.
      </p>
    </div>
  );
}
