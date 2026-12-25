import type { Mascot, OnboardingStatusResponse } from "../../api/generated";
/**
 * Linear stage cursor over the fixed queue (questions saved, their own GAIA, payment,
 * receipt, platform pick, chat handoff) — forward only, never sideways. `getStage` returns the
 * first stage not yet past; payment's "done" lives outside this state (true
 * when the backend reports the user subscribed). `isPaid` must be definitive —
 * while unknown, `useIsPaid().isPaid` is false, parking the user on payment's neutral loading state rather than skipping an unchecked gate.
 */

import {
  FIELD_NAMES,
  isKnownNeed,
  NEEDS_MAX_SELECTION,
  NEEDS_MIN_SELECTION,
  questions,
} from "../questions";
import type { OnboardingState, Stage } from "./types";

function isQuestionsComplete(s: OnboardingState): boolean {
  return s.questionIndex >= questions.length;
}

/** Q2 picks so far: chips plus "Something else" once its field is open. */
function pickCount(s: OnboardingState): number {
  return s.selectedNeeds.length + (s.otherNeedOpen ? 1 : 0);
}

/** Whether Q2 has spent all its picks. The reducer refuses further picks on
 * this; the chip row only reads it to dim what can no longer be chosen. */
export function isAtNeedsCap(s: OnboardingState): boolean {
  return pickCount(s) >= NEEDS_MAX_SELECTION;
}

export function canSubmitNeeds(s: OnboardingState): boolean {
  return (
    s.selectedNeeds.length >= NEEDS_MIN_SELECTION || s.otherNeed.trim() !== ""
  );
}

/**
 * How far the account already got, as a wizard draft — what a browser
 * with no cache resumes from, instead of re-asking Q1/Q2 and overwriting them.
 *
 * `null` means the account has answered nothing (also the signal a local
 * draft's `preferencesPersisted` is stale). Answers given part-way resume at
 * the next question. `GET /user/me` reports unset
 * onboarding as `preferences: {}`, never a missing field, so presence alone says nothing — a recorded profession is the first thing saved.
 */
export function draftFromServerPreferences(
  onboarding: OnboardingStatusResponse | undefined,
  mascot: Mascot | null | undefined,
): Partial<OnboardingState> | null {
  const preferences = onboarding?.preferences;
  if (!preferences?.profession) return null;

  const otherNeed = preferences.other_need ?? "";
  // Each answer is saved as it is given, so a profession alone no longer means
  // the questions are over: the server's stamp does.
  const reached = onboarding?.steps_reached ?? [];
  const answered =
    onboarding?.completed || reached.includes("questions_answered");
  const hasSeenReceipt = reached.includes("paid_reveal_seen");
  const pickedNeeds = (preferences.needs?.length ?? 0) > 0 || otherNeed !== "";
  const resumeAt = pickedNeeds ? 2 : 1;
  return {
    responses: {
      [FIELD_NAMES.PROFESSION]: preferences.profession,
      ...(preferences.heard_from
        ? { [FIELD_NAMES.HEARD_FROM]: preferences.heard_from }
        : {}),
    },
    questionIndex: answered ? questions.length : resumeAt,
    // A need the API no longer accepts must not come back as a chip.
    selectedNeeds: (preferences.needs ?? []).filter(isKnownNeed),
    otherNeed,
    otherNeedOpen: otherNeed !== "",
    preferencesPersisted: answered,
    // Made on any device, a GAIA of their own puts that step behind them.
    mascotChosen:
      Boolean(mascot) || reached.includes("paywall_reached") || hasSeenReceipt,
    paidRevealAcked: hasSeenReceipt,
  };
}

export function getStage(s: OnboardingState, isPaid: boolean): Stage {
  // The answers must be stored before the paywall: the link opener and the
  // first conversation are composed from them server-side.
  if (!isQuestionsComplete(s) || !s.preferencesPersisted) return "questions";
  if (!s.mascotChosen) return "customise";
  if (!isPaid) return "payment";
  if (!s.paidRevealAcked) return "paidReveal";
  if (!s.platformsConfirmed) return "platformPick";
  return "chat";
}

// One step per question, then one per stage after them.
const STAGE_PROGRESS: Record<Stage, number> = {
  questions: 0,
  customise: questions.length,
  payment: questions.length + 1,
  paidReveal: questions.length + 2,
  platformPick: questions.length + 3,
  chat: questions.length + 4,
};

export const PROGRESS_TOTAL_STEPS = STAGE_PROGRESS.chat;

export function getProgress(s: OnboardingState, stage: Stage): number {
  if (s.isRestarting) return 0;
  if (stage === "questions") return s.questionIndex;
  return STAGE_PROGRESS[stage];
}
