"use client";

import { ArrowLeft02Icon, ArrowRight02Icon } from "@icons";
import type { ReactNode } from "react";

import { StepButton } from "@/features/tasks/components/asks/StepButton";

/** What you can do, at the foot of a task's page, between the way to the one before and the one after. */
export function Dock({
  onBack,
  onNext,
  children,
}: {
  onBack?: () => void;
  onNext?: () => void;
  /** Nothing when there is nothing to press. */
  children?: ReactNode;
}) {
  return (
    <div className="flex items-center justify-center gap-3">
      <StepButton label="Previous" onStep={onBack} className="@max-md:hidden">
        <ArrowLeft02Icon className="size-5" />
      </StepButton>
      {children && (
        <div className="flex h-13 min-w-0 items-center gap-1.5 rounded-full bg-card p-1.5">
          {children}
        </div>
      )}
      <StepButton label="Next" onStep={onNext} className="@max-md:hidden">
        <ArrowRight02Icon className="size-5" />
      </StepButton>
    </div>
  );
}
