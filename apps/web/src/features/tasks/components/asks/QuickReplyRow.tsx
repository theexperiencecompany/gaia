"use client";

import { CheckedText } from "@/features/tasks/components/asks/CheckedText";
import TaskCheckbox from "@/features/tasks/components/TaskCheckbox";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { cn } from "@/lib/utils";

/** What one of them wrote, and the answer that goes out while it is ticked. */
export function QuickReplyRow({
  task: { ask },
  isTicked,
  onToggle,
}: {
  task: AskingTask;
  isTicked: boolean;
  onToggle: () => void;
}) {
  const name = ask.draft?.call_name ?? "";
  return (
    <li className="flex gap-3 py-2.5">
      <TaskCheckbox
        label={`Send to ${name}`}
        isSelected={isTicked}
        onChange={onToggle}
        isSubtask
        className="mt-1"
      />
      <div
        className={cn(
          "flex min-w-0 flex-1 gap-x-4 @max-md:flex-col",
          !isTicked && "opacity-45",
        )}
      >
        <span title={name} className="w-20 shrink-0 truncate text-ink-muted">
          {name}
        </span>
        <p dir="auto" className="min-w-0 flex-1 text-ink wrap-anywhere">
          {ask.mail && <span className="text-ink-muted">{ask.mail.said} </span>}
          <CheckedText text={ask.draft?.body ?? ""} facts={ask.facts} />
        </p>
      </div>
    </li>
  );
}
