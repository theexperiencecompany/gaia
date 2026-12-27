"use client";

import { WorkingLine } from "@/features/chat/gaia/WorkingLine";
import { AppMark } from "@/features/tasks/components/asks/AppMark";
import { SectionHeading } from "@/features/tasks/components/SectionHeading";
import { TaskRows } from "@/features/tasks/components/TaskRows";
import { useBeats } from "@/features/tasks/hooks/useBeats";
import { CHASE, NUMBERS, TRIP, WORK } from "@/features/tasks/model/guideTasks";

const BEATS = [1600, 3200];
const nothing = () => undefined;

/** Several things at once, and what GAIA does for one of them right now. */
export function GetsOn() {
  const passed = useBeats(BEATS);
  return (
    <div className="space-y-2">
      <SectionHeading
        id="guide-gaia"
        category="gaia"
        title="What GAIA is doing"
        count={3}
      />
      <TaskRows
        tasks={[CHASE, NUMBERS, TRIP]}
        onOpen={nothing}
        onToggleDone={nothing}
      />
      <div className="flex h-8 items-center gap-2.5 pl-12 text-sm text-ink-muted">
        <AppMark id="gaia" size={20} />
        <WorkingLine text={WORK[Math.min(passed, WORK.length - 1)]} />
      </div>
    </div>
  );
}
