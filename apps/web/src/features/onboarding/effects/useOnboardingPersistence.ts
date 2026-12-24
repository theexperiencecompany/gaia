"use client";

import { useOnboardingPersistence as usePersistence } from "@shared/onboarding/hooks/useOnboardingPersistence";
import type { Action, OnboardingState } from "@shared/onboarding/state/types";
import type { Dispatch } from "react";

import { onboardingProgress } from "../state/persist";

/** Keeps the wizard in step with this browser's copy of the signed-in user's progress. */
export function useOnboardingPersistence(
  userId: string,
  serverDraft: Partial<OnboardingState> | null,
  state: OnboardingState,
  dispatch: Dispatch<Action>,
): boolean {
  return usePersistence(
    userId,
    serverDraft,
    state,
    dispatch,
    onboardingProgress,
  );
}
