import { ApiError } from "@gaia/shared/api/apiError";
import { getUserTimezone } from "@gaia/shared/api/timezone";
import { useAnswersSave } from "@gaia/shared/onboarding/hooks/useAnswersSave";
import { useOnboardingPersistence } from "@gaia/shared/onboarding/hooks/useOnboardingPersistence";
import { useStepReports } from "@gaia/shared/onboarding/hooks/useStepReports";
import { useSubmission } from "@gaia/shared/onboarding/hooks/useSubmission";
import { questions } from "@gaia/shared/onboarding/questions";
import { getStage } from "@gaia/shared/onboarding/state/derive";
import { initialState } from "@gaia/shared/onboarding/state/initial";
import {
  questionRevealKey,
  usePaceStore,
} from "@gaia/shared/onboarding/state/paceStore";
import { reducer } from "@gaia/shared/onboarding/state/reducer";
import { useEffect, useReducer, useState } from "react";
import type { OnboardingPorts } from "../onboarding-ports";

export type PhoneStage = "questions" | "payment" | "chat";

const MAX_RETRIES = 2;

/** A refusal is the server's answer; only a lost or broken one is worth asking again. */
const shouldRetry = (failures: number, error: unknown) =>
  failures < MAX_RETRIES &&
  !(error instanceof ApiError && error.status >= 400 && error.status < 500);

const phoneLanguage = () => Intl.DateTimeFormat().resolvedOptions().locale;

export function useOnboardingFlow(ports: OnboardingPorts) {
  const { user, serverDraft, progress, plan } = ports;
  const [state, dispatch] = useReducer(reducer, initialState);
  const isLoaded = useOnboardingPersistence(
    user.id,
    serverDraft,
    state,
    dispatch,
    progress,
  );

  // The receipt and the app pick are the web's; the phone goes from the plan to the chat.
  const reached = getStage(state, plan.state === "active");
  const stage: PhoneStage =
    reached === "questions" || reached === "payment" ? reached : "chat";

  // What this phone already said when it was closed is simply there, not typed out again.
  // Settled before anything is drawn: a turn on the screen must not be forgotten under it.
  const [pacedFor, setPacedFor] = useState<string | null>(null);
  useEffect(() => {
    if (!isLoaded || pacedFor === user.id) return;
    const { reset, markDone } = usePaceStore.getState();
    reset();
    if (state.questionIndex > 0)
      for (const { id } of questions.slice(0, state.questionIndex + 1))
        markDone(questionRevealKey(id));
    setPacedFor(user.id);
  }, [isLoaded, pacedFor, user.id, state.questionIndex]);
  const isReady = isLoaded && pacedFor === user.id;

  const answersSave = useAnswersSave(state, dispatch, {
    save: ports.save,
    shouldRetry,
    language: phoneLanguage,
    onSaved: ports.onSaved,
  });
  const submission = useSubmission(state, {
    complete: ports.complete,
    alreadyCompleted: false,
    timezone: getUserTimezone,
    onSuccess: () => {
      progress.clearPersisted(user.id);
      ports.onFinished();
    },
  });
  // Plans cannot be bought here yet, so nobody has reached a paywall.
  const hasReachedPaywall = false;
  useStepReports(stage, isReady, hasReachedPaywall, false, ports.report);

  const isUnderway = state.questionIndex > 0;
  return {
    state,
    dispatch,
    stage,
    isReady,
    needsIntro: isReady && !state.introSeen && !isUnderway,
    finishIntro: () => {
      progress.saveIntroSeen(user.id);
      dispatch({ type: "introSeen" });
    },
    answersSave,
    submission,
  };
}
