import type { AskStep } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";

import { StoryStep } from "@/features/tasks/components/asks/StoryStep";

/** An ask that no longer waits: what was asked, and what you said. */
export function AskOver({ steps }: { steps: AskStep[] }) {
  return (
    <ol
      className={surfaceVariants({
        tone: "panel",
        className: "text-sm leading-6",
      })}
    >
      {steps.map((step, index) => (
        <StoryStep
          key={`${step.by}:${step.did}`}
          step={step}
          isFirst={false}
          isLast={index === steps.length - 1}
          isCompact
        />
      ))}
    </ol>
  );
}
