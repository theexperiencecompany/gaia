"use client";

import {
  type OnboardingSubmission,
  useSubmission,
} from "@shared/onboarding/hooks/useSubmission";
import type { OnboardingState } from "@shared/onboarding/state/types";

import { authApi } from "@/features/auth/api/authApi";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { getBrowserTimezone } from "@/lib/timezone";

/** Submits the onboarding answers for the signed-in user, only ever from their click. */
export function useOnboardingSubmission(
  state: OnboardingState,
  onSuccess: () => void,
): OnboardingSubmission {
  const alreadyCompleted = useCurrentUser()?.onboarding?.completed === true;
  return useSubmission(state, {
    complete: authApi.completeOnboarding,
    alreadyCompleted,
    timezone: getBrowserTimezone,
    onSuccess,
  });
}
