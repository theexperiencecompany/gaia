"use client";

import {
  type AnswersSave,
  useAnswersSave,
} from "@shared/onboarding/hooks/useAnswersSave";
import type { Action, OnboardingState } from "@shared/onboarding/state/types";
import { useQueryClient } from "@tanstack/react-query";
import { useLocale } from "next-intl";
import { type Dispatch, useCallback } from "react";

import { CURRENT_USER_QUERY_KEY } from "@/features/auth/hooks/useCurrentUser";
import { shouldRetryQuery } from "@/lib/queryClient";

import { saveOnboardingAnswers } from "../api/onboardingApi";
import { welcomeLanguage } from "../utils/welcomeLanguage";

/** Saves the wizard's answers in the browser's language, then refetches the cached user. */
export function useOnboardingPreferences(
  state: OnboardingState,
  dispatch: Dispatch<Action>,
): AnswersSave {
  const appLocale = useLocale();
  const queryClient = useQueryClient();
  const language = useCallback(
    () => welcomeLanguage(navigator.languages, appLocale),
    [appLocale],
  );
  return useAnswersSave(state, dispatch, {
    save: saveOnboardingAnswers,
    shouldRetry: shouldRetryQuery,
    language,
    // The cached user carries the stored answers a later visit resumes from.
    onSaved: () =>
      void queryClient.invalidateQueries({ queryKey: CURRENT_USER_QUERY_KEY }),
  });
}
