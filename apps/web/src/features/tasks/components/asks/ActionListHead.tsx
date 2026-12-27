"use client";

import { Spinner } from "@heroui/react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import TaskCheckbox from "@/features/tasks/components/TaskCheckbox";
import type {
  OwnWords,
  ShownTicks,
} from "@/features/tasks/model/askEdits.types";
import type { SameChange } from "@/features/tasks/model/sameChange";

/** From here on, ticking them one by one is work. */
const HEADED_FROM = 5;

/** Above a long list of actions: tick or untick all of them, and how far a change to all of them is. */
export function ActionListHead({
  count,
  ticks,
  own,
  same,
  hasMarks,
}: {
  count: number;
  ticks: ShownTicks;
  own?: OwnWords;
  same?: SameChange;
  /** An open one shows which of its words are its own. */
  hasMarks: boolean;
}) {
  if (count < HEADED_FROM) return null;
  const ticked = ticks.ticked.length;
  const isAll = ticked === count;
  /** Nobody chose among them, and nobody can any more. */
  const isChosen = ticked > 0 || ticks.setAll !== undefined;
  const progress = same?.progress;
  const changed = Object.keys(own?.all ?? {}).length;
  return (
    <div className="space-y-2 pb-1">
      <div className="flex min-h-8 items-center gap-3 px-4">
        {ticks.setAll && (
          <TaskCheckbox
            label={isAll ? "Untick all of them" : "Tick all of them"}
            isSelected={isAll}
            onChange={() => ticks.setAll?.(!isAll)}
            isSubtask
          />
        )}
        {progress ? (
          <p
            role="status"
            className="flex flex-1 items-center gap-2.5 tabular-nums text-ink-body"
          >
            <Spinner size="sm" />
            GAIA is changing them, {progress.done} of {progress.of} done
          </p>
        ) : (
          <p className="min-w-0 flex-1 text-ink-body">
            <span className="mr-1.5">
              {isAll || !isChosen ? `All ${count}` : `${ticked} of ${count}`}
            </span>
            {hasMarks && (
              <span className="text-ink-muted">
                Bold words are different in each one.
              </span>
            )}
          </p>
        )}
        {changed > 1 && !progress && (
          <GaiaButton
            size="sm"
            variant="quiet"
            tone="body"
            onPress={own?.clear}
            className="text-sm"
          >
            Undo all changes
          </GaiaButton>
        )}
      </div>
      {same?.missed && (
        <div role="alert" className="flex items-center gap-3 px-4 text-sm">
          <p className="text-warning">
            {same.missed.length} of them didn't change.
          </p>
          <GaiaButton
            size="sm"
            variant="default-soft"
            onPress={() =>
              same.said && same.missed && void same.run(same.said, same.missed)
            }
            className="text-sm"
          >
            Try again
          </GaiaButton>
        </div>
      )}
    </div>
  );
}
