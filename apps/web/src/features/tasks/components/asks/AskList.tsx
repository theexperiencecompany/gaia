"use client";

import { useState } from "react";

import { AskItemLine } from "@/features/tasks/components/asks/AskItemLine";
import type {
  AskGroupView,
  AskItem,
} from "@/features/tasks/model/askModel.types";

/** Everything that waits for you, under what there is to do about it. One is open at a time. */
export function AskList({
  groups,
  onOpenPage,
}: {
  groups: AskGroupView[];
  onOpenPage: (item: AskItem) => void;
}) {
  const [openId, setOpenId] = useState<string>();
  return (
    <div className="@container space-y-6">
      {groups.map((group) => (
        <section key={group.key} aria-labelledby={`asks-${group.key}`}>
          <h3
            id={`asks-${group.key}`}
            className="flex items-baseline gap-2 px-2 pb-1 text-base leading-6 font-medium text-ink"
          >
            {group.title}
            <span className="text-sm font-normal tabular-nums text-ink-faint">
              {group.items.length}
            </span>
          </h3>
          <ul>
            {group.items.map((item) => (
              <AskItemLine
                key={item.id}
                item={item}
                isOpen={item.id === openId}
                onToggle={() =>
                  setOpenId(item.id === openId ? undefined : item.id)
                }
                onOpenPage={() => onOpenPage(item)}
              />
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
