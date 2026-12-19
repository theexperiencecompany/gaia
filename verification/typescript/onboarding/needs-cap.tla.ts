/**
 * Rule: the onboarding Q2 step never holds more picks than the wizard offers
 * (NEEDS_MAX_SELECTION, chips plus an open "Something else" field), and it
 * never moves past Q2 without an answer the API accepts.
 *
 * Covers apps/web/src/features/onboarding/state/reducer.ts (toggleNeed,
 * toggleOtherNeed, setOtherNeed, submitNeeds) and derive.ts (isAtNeedsCap,
 * canSubmitNeeds). A fourth pick would reach PATCH /onboarding/preferences and
 * be refused with a 422, stranding the user on Q2; an empty Q2 is refused the
 * same way (OnboardingAnswers.require_an_answer_to_q2).
 *
 * Bounds: four chips, which is one more than the cap; the typed text is empty,
 * blank or words, the three cases canSubmitNeeds tells apart.
 */
import {
  NEEDS_MAX_SELECTION,
  type OnboardingNeed,
} from "../../../apps/web/src/features/onboarding/constants";
import { initialState } from "../../../apps/web/src/features/onboarding/state/initial";
import { reducer } from "../../../apps/web/src/features/onboarding/state/reducer";

/** Q2 is the second question; the wizard reaches it after Q1's answer. */
const Q2_INDEX = 1;

let state = { ...initialState, questionIndex: Q2_INDEX };

const onQ2 = () => state.questionIndex === Q2_INDEX;

export const toggleNeed = (
  value: "inbox" | "calendar" | "mornings" | "reminders",
) => {
  if (!onQ2()) return;
  state = reducer(state, {
    type: "toggleNeed",
    value: value as OnboardingNeed,
  });
};

export const toggleOtherNeed = () => {
  if (!onQ2()) return;
  state = reducer(state, { type: "toggleOtherNeed" });
};

export const typeOtherNeed = (value: "" | " " | "words") => {
  if (!onQ2() || !state.otherNeedOpen) return;
  state = reducer(state, { type: "setOtherNeed", value });
};

export const submitNeeds = () => {
  if (!onQ2()) return;
  state = reducer(state, { type: "submitNeeds" });
};

/** Never more picks than the wizard offers. */
export const picksWithinCap = () =>
  state.selectedNeeds.length + (state.otherNeedOpen ? 1 : 0) <=
  NEEDS_MAX_SELECTION;

/** Past Q2 only with a chip or typed words: the answer the API accepts. */
export const leavesQ2Answered = () =>
  onQ2() || state.selectedNeeds.length > 0 || state.otherNeed.trim() !== "";
