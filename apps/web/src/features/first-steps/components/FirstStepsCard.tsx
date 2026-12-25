"use client";

import { FirstStepRow } from "@/features/first-steps/components/FirstStepRow";
import { useFirstStepAction } from "@/features/first-steps/hooks/useFirstStepAction";
import { useFirstSteps } from "@/features/first-steps/hooks/useFirstSteps";

/**
 * The activation checklist in Home's page flow.
 *
 * No collapse control here, unlike the floating widget: nothing underneath it
 * needs it out of the way, and the persisted collapse is specifically about the
 * panel that overlays the app.
 */
export function FirstStepsCard() {
  const { steps, isVisible } = useFirstSteps();
  const runStep = useFirstStepAction("dashboard");

  if (!isVisible) return null;

  return (
    <section aria-labelledby="home-first-steps">
      <h2
        id="home-first-steps"
        className="px-2 pb-2 text-base leading-6 font-medium text-ink"
      >
        First steps
      </h2>
      {steps.map((step) => (
        <FirstStepRow
          key={step.key}
          step={step}
          onActivate={runStep}
          className="rounded-xl hover:bg-tint"
        />
      ))}
    </section>
  );
}
