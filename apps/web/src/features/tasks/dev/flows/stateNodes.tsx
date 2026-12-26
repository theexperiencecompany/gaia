"use client";

import { surfaceVariants } from "@shared/cards/surface";
import type { NodeProps } from "@xyflow/react";

import { type ChipTone, MetaChip } from "@/features/tasks/components/MetaChip";
import { Decide } from "@/features/tasks/dev/flows/Decide";
import type { Verdict } from "@/features/tasks/dev/flows/flow.types";
import { StateScreen } from "@/features/tasks/dev/flows/StateScreen";
import type {
  CellNode,
  HeadNode,
} from "@/features/tasks/dev/flows/stateLayout";
import { idOf } from "@/features/tasks/dev/flows/states";

export const VERDICTS: Record<Verdict, { label: string; tone: ChipTone }> = {
  good: { label: "Good", tone: "default" },
  weak: { label: "Weak", tone: "warning" },
  missing: { label: "Missing", tone: "danger" },
};

/** What a row or a column is about. */
export function HeadCard({ data: { title, isRow } }: NodeProps<HeadNode>) {
  return (
    <h2
      className={
        isRow
          ? "text-4xl leading-tight font-medium text-ink"
          : "text-5xl font-medium whitespace-nowrap text-ink-muted"
      }
    >
      {title}
    </h2>
  );
}

/** One kind of ask in one state: the screen as it is today, what is wrong with it and what to do about it. */
export function CellCard({ data: { cell, number } }: NodeProps<CellNode>) {
  const { verdict, problem, fix, shows } = cell;
  const { label, tone } = VERDICTS[verdict];
  return (
    <div className="space-y-4 text-ink">
      <div className="space-y-2">
        <div className="flex items-center gap-2 text-lg font-medium">
          {number && <span className="tabular-nums">{number}</span>}
          <MetaChip tone={tone}>{label}</MetaChip>
        </div>
        {problem && (
          <h3 className="text-xl leading-7 font-medium text-pretty">
            {problem}
          </h3>
        )}
      </div>
      {shows ? (
        // To look at: a press here would answer a task that isn't there.
        <div inert className="overflow-hidden rounded-3xl ring-1 ring-line">
          <StateScreen shows={shows} />
        </div>
      ) : (
        <p
          className={surfaceVariants({
            tone: "panel",
            className: "text-lg text-ink-muted",
          })}
        >
          There is no screen for this today
        </p>
      )}
      {fix && (
        <>
          <p className="text-lg leading-7 text-pretty text-success">{fix}</p>
          <Decide id={idOf(cell)} />
        </>
      )}
    </div>
  );
}
