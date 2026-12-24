"use client";

import { useStepReports } from "@shared/onboarding/hooks/useStepReports";
import type { Stage } from "@shared/onboarding/state/types";

import { reportOnboardingStep } from "../api/onboardingApi";

/** Reports the wizard steps only the browser sees to the server, which owns their events. */
export function useOnboardingStepReports(
  stage: Stage,
  hydrated: boolean,
  planStatusKnown: boolean,
  isRestarting: boolean,
): void {
  useStepReports(
    stage,
    hydrated,
    planStatusKnown,
    isRestarting,
    reportOnboardingStep,
  );
}
