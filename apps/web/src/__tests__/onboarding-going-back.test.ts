import { FIELD_NAMES, questions } from "@shared/onboarding/questions";
import { initialState } from "@shared/onboarding/state/initial";
import { getMessages } from "@shared/onboarding/state/messages";
import { reducer } from "@shared/onboarding/state/reducer";
import type { Action, OnboardingState } from "@shared/onboarding/state/types";
import { describe, expect, it } from "vitest";

const run = (
  actions: Action[],
  from: OnboardingState = initialState,
): OnboardingState => actions.reduce(reducer, from);

const job = (value: string): Action => ({
  type: "answer",
  field: FIELD_NAMES.PROFESSION,
  value,
});
const onQ3 = run([
  job("founder"),
  { type: "toggleNeed", value: "founder_competitors" },
  { type: "toggleNeed", value: "inbox" },
  { type: "submitNeeds" },
]);

describe("going back a question", () => {
  it("returns to the picks, still picked", () => {
    const state = reducer(onQ3, { type: "back" });

    expect(state.questionIndex).toBe(1);
    expect(state.selectedNeeds).toEqual(["founder_competitors", "inbox"]);
  });

  it.each(["founder", "I keep bees"])(
    "returns to the job %s, ready to change",
    (value) => {
      const state = run([job(value), { type: "back" }]);

      expect(state.questionIndex).toBe(0);
      expect(state.draftChoice).toBe(value);
    },
  );

  it("does not show the old answer as already sent", () => {
    const { questionIndex, ...rest } = run([job("founder"), { type: "back" }]);

    expect(
      getMessages({ ...rest, questionIndex }).map(({ type }) => type),
    ).toEqual(["bot"]);
  });

  it("does nothing on the first question or once the last is answered", () => {
    const answered = { ...onQ3, questionIndex: questions.length };

    expect(reducer(initialState, { type: "back" })).toBe(initialState);
    expect(reducer(answered, { type: "back" })).toBe(answered);
  });
});

describe("changing the job", () => {
  it("drops only the picks that belong to the old one", () => {
    const state = run(
      [{ type: "back" }, { type: "back" }, job("student")],
      onQ3,
    );

    expect(state.selectedNeeds).toEqual(["inbox"]);
  });
});
