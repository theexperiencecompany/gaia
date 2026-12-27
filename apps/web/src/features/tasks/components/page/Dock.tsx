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
    // As wide as the page above it, so the arrows stay put whatever stands between them.
    <div className="mx-auto grid w-full max-w-3xl grid-cols-[auto_1fr_auto] items-center gap-3 @max-md:grid-cols-1">
      <StepButton label="Previous" onStep={onBack} className="@max-md:hidden">
        <ArrowLeft02Icon className="size-5" />
      </StepButton>
      {children && (
        <div className="col-start-2 flex h-13 min-w-0 max-w-full items-center gap-1.5 justify-self-center rounded-full bg-card p-1.5 @max-md:col-start-1">
          {children}
        </div>
      )}
      <StepButton
        label="Next"
        onStep={onNext}
        className="col-start-3 @max-md:hidden"
      >
        <ArrowRight02Icon className="size-5" />
      </StepButton>
    </div>
  );
}
