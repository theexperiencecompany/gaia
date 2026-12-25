// @vitest-environment jsdom
/**
 * Signing in on a second device must not re-ask Q1 and Q2.
 *
 * The wizard's draft lives only in localStorage, so a new device (or cleared
 * storage) found no cache and restarted at Q1 even though the answers were
 * already on the account (`PATCH /onboarding/preferences` on Q2 confirm).
 * Answering again overwrote the stored profession and needs.
 */

import {
  FIELD_NAMES,
  type OnboardingNeed,
  questions,
} from "@shared/onboarding/questions";
import {
  draftFromServerPreferences,
  getStage,
} from "@shared/onboarding/state/derive";
import { initialState } from "@shared/onboarding/state/initial";
import { reducer } from "@shared/onboarding/state/reducer";
import { renderHook } from "@testing-library/react";
import { useReducer } from "react";
import { beforeEach, describe, expect, it } from "vitest";
import type { OnboardingData } from "@/features/auth/api/authApi";
import { useOnboardingPersistence } from "@/features/onboarding/effects/useOnboardingPersistence";
import { savePersisted } from "@/features/onboarding/state/persist";

const USER = "user_alice";

/** An onboarding block as `GET /user/me` reports it, still in progress. */
const onboardingBlock = (
  preferences: OnboardingData["preferences"],
): OnboardingData => ({
  completed: false,
  completed_at: null,
  phase: null,
  first_message_conversation_id: null,
  preferences,
});

const answeredOnServer: OnboardingData = {
  ...onboardingBlock({ profession: "founder", needs: ["inbox", "reminders"] }),
  steps_reached: ["started", "questions_answered"],
};

function renderWizard(onboarding: OnboardingData | undefined) {
  return renderHook(() => {
    const [state, dispatch] = useReducer(reducer, initialState);
    useOnboardingPersistence(
      USER,
      draftFromServerPreferences(onboarding),
      state,
      dispatch,
    );
    return state;
  });
}

describe("a device with no draft resumes from the account's answers", () => {
  beforeEach(() => localStorage.clear());

  it("opens past the questions when the server holds Q1 and Q2", () => {
    const { result } = renderWizard(answeredOnServer);

    expect(result.current.questionIndex).toBe(questions.length);
    expect(result.current.responses[FIELD_NAMES.PROFESSION]).toBe("founder");
    expect(result.current.selectedNeeds).toEqual(["inbox", "reminders"]);
    expect(result.current.preferencesPersisted).toBe(true);
  });

  it.each([
    [["questions_answered", "paid_reveal_seen"], "platformPick"],
    [["questions_answered", "paywall_reached"], "paidReveal"],
    [["questions_answered"], "customise"],
  ] as const)("after steps %j a paying user is at %s", (steps, stage) => {
    const { result } = renderWizard({
      ...answeredOnServer,
      steps_reached: [...steps],
    });

    expect(getStage(result.current, true, false)).toBe(stage);
  });

  it("never asks again somebody who dressed their GAIA on the phone", () => {
    // This browser was left in the middle of the step.
    savePersisted(USER, {
      ...initialState,
      questionIndex: questions.length,
      preferencesPersisted: true,
    });
    const { result } = renderWizard(answeredOnServer);

    expect(getStage(result.current, false, true)).toBe("payment");
  });

  it("does not send a run from before the customise step back to it", () => {
    savePersisted(USER, {
      ...initialState,
      questionIndex: questions.length,
      preferencesPersisted: true,
    });
    const [key] = Object.keys(localStorage);
    const { mascotChosen: _, ...older } = JSON.parse(
      localStorage.getItem(key) ?? "",
    );
    localStorage.setItem(key, JSON.stringify(older));

    const { result } = renderWizard(answeredOnServer);

    expect(getStage(result.current, false, false)).toBe("payment");
  });

  it("opens the customise step again after a reload in the middle of it", () => {
    savePersisted(USER, {
      ...initialState,
      questionIndex: questions.length,
      preferencesPersisted: true,
    });

    const { result } = renderWizard(answeredOnServer);

    expect(getStage(result.current, true, false)).toBe("customise");
  });

  it.each([
    [{ profession: "founder" }, 1],
    [{ profession: "founder", needs: ["inbox" as const] }, 2],
  ])(
    "resumes part-way answers %j at question index %i",
    (preferences, index) => {
      const { result } = renderWizard(onboardingBlock(preferences));

      expect(result.current.questionIndex).toBe(index);
      expect(result.current.preferencesPersisted).toBe(false);
    },
  );

  it("still starts at question one for an account that has answered nothing", () => {
    const { result } = renderWizard(onboardingBlock({}));

    expect(result.current.questionIndex).toBe(0);
  });

  it("keeps this device's own progress ahead of the server's copy", () => {
    savePersisted(USER, {
      ...initialState,
      questionIndex: 1,
      responses: { [FIELD_NAMES.PROFESSION]: "designer" },
    });

    const { result } = renderWizard(answeredOnServer);

    expect(result.current.questionIndex).toBe(1);
    expect(result.current.responses[FIELD_NAMES.PROFESSION]).toBe("designer");
  });

  it("drops a need the API no longer accepts", () => {
    // A value the enum dropped can still sit on a stored document.
    const staleNeed = "astrology" as OnboardingNeed;
    const draft = draftFromServerPreferences(
      onboardingBlock({ profession: "founder", needs: ["inbox", staleNeed] }),
    );

    expect(draft?.selectedNeeds).toEqual(["inbox"]);
  });

  it("reopens the 'Something else' field the answers were typed into", () => {
    const draft = draftFromServerPreferences(
      onboardingBlock({
        profession: "founder",
        other_need: "chasing invoices",
      }),
    );

    expect(draft?.otherNeed).toBe("chasing invoices");
    expect(draft?.otherNeedOpen).toBe(true);
  });
});
