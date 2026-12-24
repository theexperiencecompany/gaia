"use client";

import { type MutationStatus, useMutation } from "@tanstack/react-query";
import { useCallback } from "react";

import type {
  OnboardingRequest,
  OnboardingResponse,
} from "../../api/generated";
import { FIELD_NAMES, isHeardFrom } from "../questions";
import type { OnboardingState } from "../state/types";

export interface OnboardingSubmission {
  submit: () => void;
  status: MutationStatus;
}

interface SubmissionPorts {
  complete: (request: OnboardingRequest) => Promise<OnboardingResponse>;
  alreadyCompleted: boolean;
  /** Read when the user submits, on the device. */
  timezone: () => string;
  onSuccess: () => void;
}

/**
 * Submits the onboarding answers, only ever from a user's click: confirming the
 * platform step, or asking again after a failure. A failure stays failed until
 * then — an effect that re-submitted on re-render once sent 31k requests on a 422.
 */
export function useSubmission(
  state: OnboardingState,
  { complete, alreadyCompleted, timezone, onSuccess }: SubmissionPorts,
): OnboardingSubmission {
  const { mutate, status } = useMutation({
    mutationFn: (request: OnboardingRequest) => complete(request),
    retry: false,
    onSuccess: (response) => {
      if (response?.success) onSuccess();
    },
    onError: (error: unknown) => {
      console.error("[onboarding:submit] completion request failed:", error);
    },
  });

  const profession = state.responses[FIELD_NAMES.PROFESSION] ?? "";
  const otherNeed = state.otherNeed.trim();
  const heardFrom = state.responses[FIELD_NAMES.HEARD_FROM] ?? "";
  const submit = useCallback(() => {
    if (alreadyCompleted || state.isRestarting || status === "pending") return;
    mutate({
      profession,
      needs: state.selectedNeeds,
      ...(otherNeed ? { other_need: otherNeed } : {}),
      ...(isHeardFrom(heardFrom) ? { heard_from: heardFrom } : {}),
      timezone: timezone(),
    });
  }, [
    alreadyCompleted,
    state.isRestarting,
    state.selectedNeeds,
    status,
    mutate,
    profession,
    otherNeed,
    heardFrom,
    timezone,
  ]);

  return { submit, status };
}
