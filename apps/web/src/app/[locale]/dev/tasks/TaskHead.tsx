"use client";

import { TextArea } from "@heroui/react";

import { inputVariants } from "@/components/shared/controlVariants";
import { toneVariants } from "@/components/shared/tone";
import { cn } from "@/lib/utils";
import { MetaChip } from "./MetaChip";
import { ReminderChip } from "./ReminderChip";
import TaskCheckbox from "./TaskCheckbox";
import TaskIcon from "./TaskIcon";
import TaskNote from "./TaskNote";
import TaskNow from "./TaskNow";
import type { StatusFlag, Task } from "./taskModel";

const STATUS_FLAG: Record<StatusFlag, string> = {
  action_needed: "Action needed",
  needs_reply: "Needs a reply",
  waiting_for_reply: "Waiting for a reply",
};

/** What a task is: its mark and where it stands, its name, and the words under it. */
export function TaskHead({
  task,
  update,
}: {
  task: Task;
  update: (patch: Partial<Task>) => void;
}) {
  const isYours = task.assignee === "you";
  const isDone = task.state === "done";
  const title = (
    <TextArea
      aria-label="Title"
      placeholder="Task name"
      dir="auto"
      value={task.title}
      onChange={(event) => update({ title: event.target.value })}
      rows={1}
      className={inputVariants({
        variant: "inline",
        className: toneVariants({
          tone: isDone ? "faint" : "strong",
          className: cn(
            "field-sizing-content block w-full min-w-0 flex-1 resize-none text-xl leading-7 font-medium",
            isDone && "line-through decoration-zinc-600",
          ),
        }),
      })}
    />
  );

  return (
    <div className="space-y-1.5">
      {task.isReminder && (
        <ReminderChip onPress={() => update({ isReminder: false })} />
      )}
      {isYours ? (
        <div className="flex items-start gap-3">
          <span className="flex h-7 shrink-0 items-center">
            <TaskCheckbox
              label={isDone ? "Reopen" : "Mark done"}
              isSelected={isDone}
              priority={task.priority}
              onChange={(done) =>
                update({ state: done ? "done" : "open", doneToday: done })
              }
            />
          </span>
          {title}
        </div>
      ) : (
        <div className="space-y-3">
          <div className="flex items-center gap-3">
            <TaskIcon task={task} onChange={(icon) => update({ icon })} />
            <TaskNow task={task} />
          </div>
          {title}
        </div>
      )}
      {/* One body under the name: your notes on a to-do, the brief on GAIA's task. */}
      {!task.isReminder && (
        <TaskNote
          label={isYours ? "Description" : "What GAIA should do"}
          placeholder={isYours ? "Add a note" : "Add details for GAIA"}
          value={(isYours ? task.description : task.instructions) ?? ""}
          onChange={(text) =>
            update(isYours ? { description: text } : { instructions: text })
          }
        />
      )}
      {task.statusFlags && task.statusFlags.length > 0 && (
        <div className="flex flex-wrap gap-1.5 pt-1">
          {task.statusFlags.map((flag) => (
            <MetaChip key={flag} tone="warning">
              {STATUS_FLAG[flag]}
            </MetaChip>
          ))}
        </div>
      )}
    </div>
  );
}
