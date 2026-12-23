// @vitest-environment jsdom
/**
 * A visitor who answered role, pains and chat app on /demo must not be asked them
 * again after signing up: a new account's onboarding opens at the first
 * question the demo did not cover.
 */
import { renderHook } from "@testing-library/react";
import { useReducer } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { OnboardingData } from "@/features/auth/api/authApi";
import { FIELD_NAMES, questions } from "@/features/onboarding/constants";
import { useOnboardingPersistence } from "@/features/onboarding/effects/useOnboardingPersistence";
import {
  type DemoAnswers,
  saveDemoAnswers,
} from "@/features/onboarding/state/demoHandoff";
import { draftFromServerPreferences } from "@/features/onboarding/state/derive";
import { initialState } from "@/features/onboarding/state/initial";
import { reducer } from "@/features/onboarding/state/reducer";

const USER = "user_new";
const HEARD_FROM_INDEX = questions.findIndex(
  (q) => q.fieldName === FIELD_NAMES.HEARD_FROM,
);

const founderDemo: DemoAnswers = {
  profession: "founder",
  needs: ["inbox", "founder_competitors"],
  platform: "whatsapp",
  heardFrom: null,
};

function renderWizard(onboarding?: OnboardingData) {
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

describe("onboarding resumes from the /demo answers", () => {
  beforeEach(() => localStorage.clear());

  it("skips role and pains and opens on where they heard of GAIA", () => {
    saveDemoAnswers(founderDemo);

    const { result } = renderWizard();

    expect(result.current.questionIndex).toBe(HEARD_FROM_INDEX);
    expect(result.current.responses[FIELD_NAMES.PROFESSION]).toBe("founder");
    expect(result.current.selectedNeeds).toEqual([
      "inbox",
      "founder_competitors",
    ]);
    expect(result.current.preferredPlatform).toBe("whatsapp");
  });

  it("closes every question when the outreach link named the source", () => {
    saveDemoAnswers({ ...founderDemo, heardFrom: "linkedin" });

    const { result } = renderWizard();

    expect(result.current.questionIndex).toBe(questions.length);
    expect(result.current.responses[FIELD_NAMES.HEARD_FROM]).toBe("linkedin");
  });

  it("drops a role pain that belongs to another role", () => {
    saveDemoAnswers({ ...founderDemo, needs: ["inbox", "sales_leads"] });

    const { result } = renderWizard();

    expect(result.current.selectedNeeds).toEqual(["inbox"]);
  });

  it("asks Q1 in their own words when the demo role was Other", () => {
    saveDemoAnswers({ ...founderDemo, profession: "other", needs: ["inbox"] });

    const { result } = renderWizard();

    expect(result.current.questionIndex).toBe(0);
    expect(result.current.responses[FIELD_NAMES.PROFESSION]).toBeUndefined();
    expect(result.current.selectedNeeds).toEqual(["inbox"]);
  });

  it("does not ask for the source again once an Other role is typed in", () => {
    saveDemoAnswers({
      profession: "other",
      needs: ["inbox"],
      platform: "whatsapp",
      heardFrom: "linkedin",
    });
    const { result } = renderWizard();

    const answered = reducer(result.current, {
      type: "answer",
      field: FIELD_NAMES.PROFESSION,
      value: "beekeeper",
    });
    const finished = reducer(answered, { type: "submitNeeds" });

    expect(questions[answered.questionIndex].fieldName).toBe(FIELD_NAMES.NEEDS);
    expect(finished.questionIndex).toBe(questions.length);
    expect(finished.responses[FIELD_NAMES.HEARD_FROM]).toBe("linkedin");
  });

  it("keeps the demo's answers when the wizard cannot store its own copy", () => {
    saveDemoAnswers(founderDemo);
    const setItem = vi
      .spyOn(Storage.prototype, "setItem")
      .mockImplementation(() => {
        throw new DOMException("full", "QuotaExceededError");
      });

    const { rerender } = renderWizard();
    rerender();
    setItem.mockRestore();

    expect(localStorage.getItem("gaia.demo.answers.v1")).not.toBeNull();
  });

  it("never overrides answers the account already stored", () => {
    saveDemoAnswers(founderDemo);

    const { result } = renderWizard({
      completed: false,
      completed_at: null,
      phase: null,
      first_message_conversation_id: null,
      preferences: { profession: "sales", needs: ["sales_leads"] },
    });

    expect(result.current.responses[FIELD_NAMES.PROFESSION]).toBe("sales");
    expect(result.current.selectedNeeds).toEqual(["sales_leads"]);
    expect(result.current.preferredPlatform).toBeNull();
  });

  it("ignores storage that is not the demo's shape", () => {
    localStorage.setItem("gaia.demo.answers.v1", "{not json");

    const { result } = renderWizard();

    expect(result.current.questionIndex).toBe(0);
  });
});
