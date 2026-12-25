/**
 * Top-level orchestrator hook for the onboarding flow. Wires the reducer to
 * every effect (persistence, the answers save, step reports) and exposes the derived stage, the
 * click-driven `submission`, and a `restart` action that wipes local state and
 * asks the server to reset.
 *
 * The stage cursor needs one fact this reducer does not own — whether the
 * user is subscribed — so it is read here and passed into `getStage`.
 */

"use client";

import type { AnswersSave } from "@shared/onboarding/hooks/useAnswersSave";
import type { OnboardingSubmission } from "@shared/onboarding/hooks/useSubmission";
import {
  draftFromServerPreferences,
  getStage,
} from "@shared/onboarding/state/derive";
import { initialState } from "@shared/onboarding/state/initial";
import { usePaceStore } from "@shared/onboarding/state/paceStore";
import { reducer } from "@shared/onboarding/state/reducer";
import type {
  Action,
  OnboardingState,
  Stage,
} from "@shared/onboarding/state/types";
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo, useReducer } from "react";
import {
  CURRENT_USER_QUERY_KEY,
  patchCurrentUser,
  useCurrentUser,
  useCurrentUserIsFresh,
} from "@/features/auth/hooks/useCurrentUser";
import { useIsPaid } from "@/features/pricing/hooks/useIsPaid";
import { track } from "@/lib/analytics";
import { toast } from "@/lib/toast";
import { resetOnboarding } from "../api/onboardingApi";
import { useOnboardingPersistence } from "../effects/useOnboardingPersistence";
import { useOnboardingPreferences } from "../effects/useOnboardingPreferences";
import { useOnboardingStepReports } from "../effects/useOnboardingStepReports";
import { onboardingProgress } from "../state/persist";
import { useOnboardingSubmission } from "./useOnboardingSubmission";

interface UseOnboardingReturn {
  state: OnboardingState;
  stage: Stage;
  dispatch: React.Dispatch<Action>;
  /** Whether the intro has already been watched; `null` until storage is read. */
  introSeen: boolean | null;
  markIntroSeen: () => void;
  restart: () => Promise<void>;
  submission: OnboardingSubmission;
  answersSave: AnswersSave;
}

export function useOnboarding(): UseOnboardingReturn {
  const queryClient = useQueryClient();
  const user = useCurrentUser();
  const userId = user?.user_id ?? "";
  const onboarding = user?.onboarding;
  const mascot = user?.mascot;
  // The persisted user cache paints first and may predate a server-side
  // reset; the draft is only reconciled against an answer from this session.
  const userIsFresh = useCurrentUserIsFresh();
  const [state, dispatch] = useReducer(reducer, initialState);
  const { isPaid, isUnknown: planStatusUnknown } = useIsPaid();
  const stage = getStage(state, isPaid);

  // Stable per user record: the hydrate effect takes it as a dependency.
  const serverDraft = useMemo(
    () => draftFromServerPreferences(onboarding, mascot),
    [onboarding, mascot],
  );

  const hydrated = useOnboardingPersistence(
    userIsFresh ? userId : "",
    serverDraft,
    state,
    dispatch,
  );
  const answersSave = useOnboardingPreferences(state, dispatch);

  // The onboarding endpoint's `user` is the raw stored document, not the
  // /user/me contract; refetching keeps the one source of truth honest.
  const handleSubmissionSuccess = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: CURRENT_USER_QUERY_KEY });
  }, [queryClient]);
  const submission = useOnboardingSubmission(state, handleSubmissionSuccess);

  useOnboardingStepReports(
    stage,
    hydrated,
    !planStatusUnknown,
    state.isRestarting,
  );

  const markIntroSeen = useCallback(() => {
    onboardingProgress.saveIntroSeen(userId);
    dispatch({ type: "introSeen" });
  }, [userId]);

  // Every part of a restart lives here: the caches (wizard blob, intro flag,
  // typed-line pacing), the reducer, the user record and the server reset.
  const restart = useCallback(async () => {
    if (state.isRestarting) return;

    // Captured before the reset, so the event says where the user gave up.
    track("onboarding:restarted", { from_stage: stage });
    onboardingProgress.clearPersisted(userId);
    onboardingProgress.clearIntroSeen(userId);
    usePaceStore.getState().reset();
    dispatch({ type: "restartStart" });
    patchCurrentUser(queryClient, { onboarding: undefined });

    try {
      await resetOnboarding();
    } catch (error) {
      console.error("Failed to reset onboarding on server:", error);
      toast.error(
        "We reset locally, but the server reset didn't fully complete.",
      );
    } finally {
      dispatch({ type: "restartDone" });
    }
  }, [state.isRestarting, stage, userId, queryClient]);

  return {
    state,
    stage,
    dispatch,
    introSeen: state.introSeen,
    markIntroSeen,
    restart,
    submission,
    answersSave,
  };
}
