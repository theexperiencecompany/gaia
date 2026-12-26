import type { AskStep } from "@shared/api/generated";
import type { ReactNode } from "react";

import { StoryStep } from "@/features/tasks/components/asks/StoryStep";

/** What led to an ask, one step under the other on a line, down to what is asked now. */
export function Story({
  steps = [],
  isCompact = false,
  children,
}: {
  steps?: AskStep[];
  isCompact?: boolean;
  /** Where it stands now. */
  children: ReactNode;
}) {
  return (
    <ol>
      {steps.map((step, index) => (
        <StoryStep
          key={`${step.at}:${step.did}`}
          step={step}
          isFirst={index === 0}
          isCompact={isCompact}
        />
      ))}
      {children}
    </ol>
  );
}
