"use client";

import type { PublicWorkflowStep } from "@/types/features/workflowTypes";
import WorkflowSteps from "../shared/WorkflowSteps";
import { STEPS_CARD_SURFACE } from "./stepsCardSurface";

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
