"use client";

import { surfaceVariants } from "@shared/cards/surface";
import type { PublicWorkflowStep } from "@/types/features/workflowTypes";
import WorkflowSteps from "../shared/WorkflowSteps";

// Shared surface for every "steps" card (tabbed Steps/History panel, read-only
// previews) so they never drift in background/radius. `lg:h-full` (not
// `h-full`) so a vertically stacked layout grows to content and the page scrolls.
export const STEPS_CARD_SURFACE = surfaceVariants({
  tone: "panel",
  className: "flex min-h-0 w-full flex-col overflow-hidden lg:h-full",
});

interface WorkflowStepsPreviewCardProps {
  steps: PublicWorkflowStep[];
  emptyMessage?: string;
}

export default function WorkflowStepsPreviewCard({
  steps,
  emptyMessage = "Steps will be generated when this workflow runs.",
}: Readonly<WorkflowStepsPreviewCardProps>) {
  return (
    <div className={STEPS_CARD_SURFACE}>
      <div className="mb-1 flex items-center gap-2 px-2 pt-1">
        <span className="text-sm font-medium text-ink">Steps</span>
      </div>
      <div className="scrollbar-hover min-h-0 flex-1 overflow-y-auto px-2 py-2">
        {steps.length ? (
          <WorkflowSteps steps={steps} />
        ) : (
          <div className="py-6 text-center text-sm text-ink-faint">
            {emptyMessage}
          </div>
        )}
      </div>
    </div>
  );
}
