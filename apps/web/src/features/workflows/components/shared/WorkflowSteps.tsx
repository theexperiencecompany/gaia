"use client";

import WorkflowStep from "./WorkflowStep";

interface WorkflowStepsProps {
  steps: Array<{
    id: string;
    title: string;
    description: string;
    category: string;
  }>;
  size?: "small" | "large";
}

export default function WorkflowSteps({
  steps,
  size = "small",
}: Readonly<WorkflowStepsProps>) {
  const timelineLeftPosition = size === "large" ? "left-[15px]" : "left-[13px]";
  const timelineTopPosition = size === "large" ? "top-5" : "top-4";

  return (
    <div className="relative pb-5">
      <div
        className={`absolute ${timelineTopPosition} bottom-8 ${timelineLeftPosition} w-px bg-linear-to-b from-accent via-accent/80 to-transparent`}
      />

      <div className="space-y-6">
        {steps.map((step, index) => (
          <WorkflowStep key={step.id} step={step} index={index} size={size} />
        ))}
      </div>
    </div>
  );
}
