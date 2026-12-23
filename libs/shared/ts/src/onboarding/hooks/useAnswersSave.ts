"use client";

import { type MutationStatus, useMutation } from "@tanstack/react-query";
import { type Dispatch, useCallback, useEffect, useMemo, useRef } from "react";

import type { OnboardingAnswers } from "../../api/generated";
import { FIELD_NAMES, isHeardFrom, questions } from "../questions";
import type { Action, OnboardingState } from "../state/types";

export interface AnswersSave {
  status: MutationStatus;
  retry: () => void;
}

interface AnswersSavePorts {
  save: (answers: OnboardingAnswers) => Promise<unknown>;
  /** Which failures are worth another attempt before the user is asked. */
  shouldRetry: (failureCount: number, error: unknown) => boolean;
  /** Read at save time, on the device: a server render has no language. */
  language: () => string;
  /** The account's cached copy of the answers is out of date. */
  onSaved: () => void;
}

/**
 * Persists the answers (profession, needs, where they heard of GAIA) the
 * moment the last question is confirmed: the
 * platform-link opener and the first chat are composed from the stored answers.
 * The wizard holds on the questions stage until this lands; a network or 5xx
 * failure retries with backoff, and one that still fails waits on "Try again".
 */
export function useAnswersSave(
  state: OnboardingState,
  dispatch: Dispatch<Action>,
  { save: saveAnswers, shouldRetry, language, onSaved }: AnswersSavePorts,
): AnswersSave {
  const questionsComplete = state.questionIndex >= questions.length;
  const profession = state.responses[FIELD_NAMES.PROFESSION];
  const heardFrom = state.responses[FIELD_NAMES.HEARD_FROM];
  const { selectedNeeds, preferencesPersisted, isRestarting } = state;
  const otherNeed = state.otherNeed.trim();

  const answers = useMemo<OnboardingAnswers | null>(() => {
    if (!profession || (selectedNeeds.length === 0 && !otherNeed)) return null;
    return {
      profession,
      needs: selectedNeeds,
      ...(otherNeed ? { other_need: otherNeed } : {}),
      ...(heardFrom && isHeardFrom(heardFrom) ? { heard_from: heardFrom } : {}),
    };
  }, [profession, selectedNeeds, otherNeed, heardFrom]);

  const { mutate, status, reset } = useMutation({
    mutationFn: (answers: OnboardingAnswers) => saveAnswers(answers),
    retry: shouldRetry,
    // The cached user carries the stored answers a later visit resumes from.
    onSuccess: () => {
      dispatch({ type: "preferencesPersisted" });
      onSaved();
    },
    onError: (error: unknown) => {
      console.error("[onboarding] saving your answers failed:", error);
    },
  });

  const pending = questionsComplete && !preferencesPersisted && !isRestarting;
  const save = useCallback(() => {
    if (pending && answers) mutate({ ...answers, language: language() });
  }, [pending, answers, language, mutate]);

  // A ref, not the mutation status: StrictMode re-runs the effect before the
  // first mutate has re-rendered as pending, and the answers must go out once.
  const autoSavedRef = useRef(false);
  useEffect(() => {
    if (isRestarting) {
      autoSavedRef.current = false;
      reset();
      return;
    }
    if (!pending || !answers || autoSavedRef.current) return;
    autoSavedRef.current = true;
    save();
  }, [isRestarting, pending, answers, save, reset]);

  return { status: preferencesPersisted ? "success" : status, retry: save };
}
