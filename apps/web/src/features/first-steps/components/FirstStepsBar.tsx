"use client";

import { Press } from "@/components/card-kit/press";
import { ChevronDown } from "@/components/shared/icons";
import { FirstStepRow } from "@/features/first-steps/components/FirstStepRow";
import { useFirstStepAction } from "@/features/first-steps/hooks/useFirstStepAction";
import type { FirstStepStatus } from "@/types/features/firstStepsTypes";

interface FirstStepsBarProps {
  steps: readonly FirstStepStatus[];
  isOpen: boolean;
  onToggle: () => void;
}

/** What to do first, as one quiet bar with its progress; pressed, it opens to the steps. */
export function FirstStepsBar({
  steps,
  isOpen,
  onToggle,
}: Readonly<FirstStepsBarProps>) {
  const runStep = useFirstStepAction("widget");
  const count = `${steps.filter(({ done }) => done).length} of ${steps.length}`;
  return (
    <section aria-label="First steps" className="rounded-3xl bg-card">
      <Press
        aria-expanded={isOpen}
        onPress={onToggle}
        className="flex h-12 w-full cursor-pointer items-center gap-3 px-4"
      >
        <span className="text-sm font-medium text-ink">First steps</span>
        <span aria-hidden className="flex flex-1 gap-1">
          {steps.map(({ key, done }) => (
            <span
              key={key}
              className={`h-1 flex-1 rounded-full ${done ? "bg-contrast" : "bg-control"}`}
            />
          ))}
        </span>
        <span className="text-sm font-medium text-ink-faint tabular-nums">
          {count}
        </span>
        <ChevronDown
          width={18}
          height={18}
          className={`text-ink-faint transition-transform duration-200 ${isOpen ? "rotate-180" : ""}`}
        />
      </Press>
      <div
        className={`grid transition-[grid-template-rows] duration-200 ease-out motion-reduce:transition-none ${isOpen ? "grid-rows-[1fr]" : "grid-rows-[0fr]"}`}
      >
        <div className="overflow-hidden" inert={!isOpen || undefined}>
          <div className="flex flex-col px-2 pb-2">
            {steps.map((step) => (
              <FirstStepRow key={step.key} step={step} onActivate={runStep} />
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
