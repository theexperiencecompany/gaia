"use client";

import { useState } from "react";

import { AskRow } from "@/features/tasks/components/asks/AskRow";
import { type AskingTask, groupsOf } from "@/features/tasks/model/askModel";

/** Everything that waits for you, under what there is to do about it. One is open at a time. */
export function AskList({
  tasks,
  onOpenPage,
}: {
  tasks: AskingTask[];
  onOpenPage: (task: AskingTask) => void;
}) {
  const [openId, setOpenId] = useState<string>();
  return (
    <div className="@container space-y-6">
      {groupsOf(tasks).map((group) => (
        <section key={group.key} aria-labelledby={`asks-${group.key}`}>
          <h3
            id={`asks-${group.key}`}
            className="flex items-baseline gap-2 px-2 pb-1 text-base leading-6 font-medium text-ink"
          >
            {group.title}
            <span className="text-sm font-normal tabular-nums text-ink-faint">
              {group.tasks.length}
            </span>
          </h3>
          <ul>
            {group.tasks.map((task) => (
              <AskRow
                key={task.id}
                task={task}
                isOpen={task.id === openId}
                onToggle={() =>
                  setOpenId(task.id === openId ? undefined : task.id)
                }
                onOpenPage={() => onOpenPage(task)}
              />
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
