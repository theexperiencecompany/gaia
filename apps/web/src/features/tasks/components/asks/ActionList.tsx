"use client";

import type { AskAction } from "@shared/api/generated";
import { useState } from "react";

import { ActionRow } from "@/features/tasks/components/asks/ActionRow";
import type { Ticks } from "@/features/tasks/hooks/useTicks";

/** Several actions one answer is for; one at a time opens to what it says. */
export function ActionList({
  actions,
  ticks,
}: {
  actions: AskAction[];
  ticks: Ticks;
}) {
  const [openId, setOpenId] = useState<string>();
  return (
    <ul className="-my-1 max-h-[60vh] divide-y divide-line overflow-y-auto">
      {actions.map((action) => (
        <ActionRow
          key={action.id}
          action={action}
          isTicked={ticks.isTicked(action.id)}
          onTick={() => ticks.toggle(action.id)}
          isOpen={action.id === openId}
          onOpen={() => setOpenId(action.id === openId ? undefined : action.id)}
        />
      ))}
    </ul>
  );
}
