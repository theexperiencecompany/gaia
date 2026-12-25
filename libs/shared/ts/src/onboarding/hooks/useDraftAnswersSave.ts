"use client";

import { useEffect, useRef } from "react";

import type { OnboardingDraft } from "../../api/generated";
import { FIELD_NAMES, questions } from "../questions";
import type { OnboardingState } from "../state/types";

/**
 * Saves the answers after each question but the last (the full save covers
 * that one), so leaving part-way loses nothing on any device. A failure is
 * only logged: the wizard goes on, and the full save still has to succeed.
 */
export function useDraftAnswersSave(
  state: OnboardingState,
  saveDraft: (draft: OnboardingDraft) => Promise<unknown>,
): void {
  const { questionIndex, selectedNeeds, isRestarting } = state;
  const profession = state.responses[FIELD_NAMES.PROFESSION];
  const otherNeed = state.otherNeed.trim();
  const midway = questionIndex > 0 && questionIndex < questions.length;
  const sentRef = useRef("");

  useEffect(() => {
    if (isRestarting) sentRef.current = "";
    if (isRestarting || !midway || !profession) return;
    // Chips are still being toggled until Q2 is confirmed.
    const draft: OnboardingDraft =
      questionIndex === 1
        ? { profession }
        : {
            profession,
            needs: selectedNeeds,
            ...(otherNeed ? { other_need: otherNeed } : {}),
          };
    const payload = JSON.stringify(draft);
    if (sentRef.current === payload) return;
    sentRef.current = payload;
    saveDraft(draft).catch((error: unknown) => {
      sentRef.current = "";
      console.error("[onboarding] saving your answers so far failed:", error);
    });
  }, [
    isRestarting,
    midway,
    profession,
    questionIndex,
    selectedNeeds,
    otherNeed,
    saveDraft,
  ]);
}
