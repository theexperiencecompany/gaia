import { surfaceVariants } from "@shared/cards/surface";
import type { ReactNode } from "react";

interface NumberedStep {
  name: string;
  body: ReactNode;
}

export default function NumberedSteps({
  steps,
}: {
  readonly steps: readonly NumberedStep[];
}) {
  return (
    <ol className="space-y-4 text-left">
      {steps.map((step, index) => (
        <li
          key={step.name}
          className={surfaceVariants({
            tone: "panel",
            className: "rounded-[2rem] flex items-start gap-4 sm:p-6",
          })}
        >
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-accent-soft text-sm font-semibold text-accent">
            {index + 1}
          </span>
          <div className="min-w-0 flex-1">
            <h3 className="mb-1 text-base font-semibold text-ink-strong">
              {step.name}
            </h3>
            <div className="text-sm leading-relaxed text-ink-muted">
              {step.body}
            </div>
          </div>
        </li>
      ))}
    </ol>
  );
}
