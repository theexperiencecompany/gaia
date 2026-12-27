"use client";

import { surfaceVariants } from "@shared/cards/surface";

import { RichContentRenderer } from "@/features/chat/components/interface/RichContentRenderer";
import { Folded } from "@/features/tasks/components/asks/Folded";
import { RunTrace } from "@/features/tasks/components/page/RunTrace";
import { Section } from "@/features/tasks/components/Section";
import type { TaskRun } from "@/features/tasks/model/taskModel.types";

/** What came of a task the last time, whole, and behind it how GAIA got there. */
export function LatestRun({ run: { summary, trace } }: { run: TaskRun }) {
  return (
    <div className={surfaceVariants({ className: "space-y-3" })}>
      <Folded text={summary}>
        <RichContentRenderer content={summary} />
      </Folded>
      {trace.length > 0 && (
        <Section title="How GAIA got there">
          <RunTrace trace={trace} />
        </Section>
      )}
    </div>
  );
}
