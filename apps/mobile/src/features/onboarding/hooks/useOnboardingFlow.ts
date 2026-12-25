import { ApiError } from "@gaia/shared/api/apiError";
import { getUserTimezone } from "@gaia/shared/api/timezone";
import { useAnswersSave } from "@gaia/shared/onboarding/hooks/useAnswersSave";
import { useOnboardingPersistence } from "@gaia/shared/onboarding/hooks/useOnboardingPersistence";
import { useStepReports } from "@gaia/shared/onboarding/hooks/useStepReports";
import { useSubmission } from "@gaia/shared/onboarding/hooks/useSubmission";
import { getStage } from "@gaia/shared/onboarding/state/derive";
import { initialState } from "@gaia/shared/onboarding/state/initial";
import { reducer } from "@gaia/shared/onboarding/state/reducer";
import { useReducer, useState } from "react";
import type { OnboardingPorts } from "../onboarding-ports.types";
import { type PhoneStep, stepAt } from "../steps";

const MAX_RETRIES = 2;

/** A refusal is the server's answer; only a lost or broken one is worth asking again. */
const shouldRetry = (failures: number, error: unknown) =>
  failures < MAX_RETRIES &&
  !(error instanceof ApiError && error.status >= 400 && error.status < 500);

const phoneLanguage = () => Intl.DateTimeFormat().resolvedOptions().locale;

/** Where someone is in onboarding, what they answered, and every way on from there. */
export function useOnboardingFlow(ports: OnboardingPorts) {
  const { user, serverDraft, progress, passedSteps, plan, planStore } = ports;
  const [state, dispatch] = useReducer(reducer, initialState);
  const [passed, setPassed] = useState(() => passedSteps.load(user.id));
  const isReady = useOnboardingPersistence(
    user.id,
    serverDraft,
    state,
    dispatch,
    progress,
  );
  const isPaid = plan.state === "active";
  const step = stepAt({
    hasMet: state.introSeen === true,
    questionIndex: state.questionIndex,
    isSaved: state.preferencesPersisted,
    isPaid,
    passed,
  });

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
      passedSteps.clear(user.id);
      ports.onFinished();
    },
  });
  const isSelling =
    step === "plan" &&
    state.preferencesPersisted &&
    plan.state === "none" &&
    planStore !== undefined &&
    planStore.status !== "not-sold";
  useStepReports(
    // The phone keeps its own record of who is past the wardrobe.
    getStage({ ...state, mascotChosen: passed.includes("customise") }, isPaid),
    isReady,
    isSelling && planStore.status === "ready",
    false,
    ports.report,
  );

  const remember = (next: PhoneStep[]) => {
    setPassed(next);
    passedSteps.save(user.id, next);
  };
  return {
    state,
    dispatch,
    step,
    isReady,
    /** The plans are what they see now. */
    isSelling,
    meet: () => {
      progress.saveIntroSeen(user.id);
      dispatch({ type: "introSeen" });
    },
    pass: (done: PhoneStep) =>
      remember([...passed.filter((step) => step !== done), done]),
    /** Back to a step only the phone has, or to the question before. */
    unpass: (undone: PhoneStep) =>
      remember(passed.filter((step) => step !== undone)),
    answersSave,
    submission,
  };
}
