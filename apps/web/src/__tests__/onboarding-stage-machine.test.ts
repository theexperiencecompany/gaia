import { OPTION_STYLE } from "@shared/cards/option-style";
import {
  FIELD_NAMES,
  needOptions,
  needOptionsFor,
  OTHER_NEED_OPTION,
  professionOptions,
  questions,
} from "@shared/onboarding/questions";
import { canSubmitNeeds, getStage } from "@shared/onboarding/state/derive";
import { initialState } from "@shared/onboarding/state/initial";
import { getMessages } from "@shared/onboarding/state/messages";
import { reducer } from "@shared/onboarding/state/reducer";
import type { Action, OnboardingState } from "@shared/onboarding/state/types";
import type { Message } from "@shared/onboarding/types";
import { describe, expect, it } from "vitest";

function apply(state: OnboardingState, ...actions: Action[]): OnboardingState {
  return actions.reduce(reducer, state);
}

const answeredQuestions = apply(
  initialState,
  { type: "answer", field: FIELD_NAMES.PROFESSION, value: "founder" },
  { type: "toggleNeed", value: "inbox" },
  { type: "submitNeeds" },
  { type: "answer", field: FIELD_NAMES.HEARD_FROM, value: "friend" },
  { type: "preferencesPersisted" },
);
const madeTheirOwn = apply(answeredQuestions, { type: "mascotChosen" });

describe("onboarding stage machine", () => {
  it("walks the paid-first queue in order", () => {
    const paid = true;
    expect(getStage(initialState, paid, false)).toBe("questions");

    let state = apply(initialState, {
      type: "answer",
      field: FIELD_NAMES.PROFESSION,
      value: "founder",
    });
    expect(getStage(state, paid, false)).toBe("questions");

    state = apply(state, { type: "toggleNeed", value: "inbox" });
    state = apply(state, { type: "submitNeeds" });
    expect(getStage(state, paid, false)).toBe("questions");

    state = apply(state, {
      type: "answer",
      field: FIELD_NAMES.HEARD_FROM,
      value: "friend",
    });
    expect(getStage(state, paid, false)).toBe("questions");

    state = apply(state, { type: "preferencesPersisted" });
    expect(getStage(state, paid, false)).toBe("customise");

    state = apply(state, { type: "mascotChosen" });
    expect(getStage(state, paid, false)).toBe("paidReveal");

    state = apply(state, { type: "ackPaidReveal" });
    expect(getStage(state, paid, false)).toBe("platformPick");

    state = apply(state, { type: "skipPlatforms" });
    expect(getStage(state, paid, false)).toBe("chat");
  });

  it("holds answered questions until the answers are stored", () => {
    // Past this point the link opener and the first chat read the stored
    // answers; a failed save must not let the user on with them lost.
    const unsaved = { ...answeredQuestions, preferencesPersisted: false };
    expect(getStage(unsaved, false, false)).toBe("questions");
    expect(getStage(unsaved, true, false)).toBe("questions");
  });

  it("has them make GAIA their own before the plans, paid or not", () => {
    expect(getStage(answeredQuestions, false, false)).toBe("customise");
    expect(getStage(answeredQuestions, true, false)).toBe("customise");
  });

  it("parks an unpaid user on the payment stage", () => {
    expect(getStage(madeTheirOwn, false, false)).toBe("payment");
  });

  it("skips the payment stage entirely for an already-subscribed user", () => {
    // No payment-specific state is ever set: the stage is done the moment
    // the backend reports a subscription.
    expect(getStage(madeTheirOwn, true, false)).toBe("paidReveal");
  });

  it("never advances past payment on an unknown plan status", () => {
    // `useIsPaid().isPaid` is false while unknown, so the queue holds.
    const acked = apply(
      madeTheirOwn,
      { type: "ackPaidReveal" },
      { type: "skipPlatforms" },
    );
    expect(getStage(acked, false, false)).toBe("payment");
  });

  it("advances the platform stage when a platform is connected", () => {
    const state = apply(
      madeTheirOwn,
      { type: "ackPaidReveal" },
      { type: "platformConnected", platform: "telegram" },
    );
    expect(state.connectedPlatform).toBe("telegram");
    expect(getStage(state, true, false)).toBe("chat");
  });
});

describe("Q2 multi-select", () => {
  it("blocks submission until at least one need is picked", () => {
    const afterQ1 = apply(initialState, {
      type: "answer",
      field: FIELD_NAMES.PROFESSION,
      value: "founder",
    });
    expect(canSubmitNeeds(afterQ1)).toBe(false);

    const attempted = apply(afterQ1, { type: "submitNeeds" });
    expect(attempted.questionIndex).toBeLessThan(questions.length);
    expect(getStage(attempted, true, false)).toBe("questions");
  });

  it("toggles a need off again", () => {
    const state = apply(
      initialState,
      { type: "toggleNeed", value: "inbox" },
      { type: "toggleNeed", value: "reminders" },
      { type: "toggleNeed", value: "inbox" },
    );
    expect(state.selectedNeeds).toEqual(["reminders"]);
  });

  it("serializes needs as backend OnboardingNeed values", () => {
    const state = apply(
      initialState,
      { type: "toggleNeed", value: "grunt_work" },
      { type: "toggleNeed", value: "tools" },
    );
    // Order is selection order, and every value is a known option.
    expect(state.selectedNeeds).toEqual(["grunt_work", "tools"]);
    for (const need of state.selectedNeeds) {
      expect(needOptions.some((o) => o.value === need)).toBe(true);
    }
  });

  it("has an icon and a tint for every option the chips render", () => {
    // The chips destructure `OPTION_STYLE[value]` unconditionally — a missing
    // entry is a render crash, not a blank chip.
    const everyNeed = professionOptions.flatMap((profession) =>
      needOptionsFor(profession.value),
    );
    for (const option of [
      ...professionOptions,
      ...everyNeed,
      OTHER_NEED_OPTION,
    ]) {
      const style = OPTION_STYLE[option.value];
      expect(style?.icon).toBeTypeOf("function");
      expect(style?.tint.idle).toMatch(/^bg-\S+ text-\S+$/);
      expect(style?.tint.active).toMatch(/^bg-\S+ text-\S+$/);
    }
  });

  it("offers the six shared pains and never the catch-all", () => {
    expect(needOptions.map((o) => o.value)).toEqual([
      "inbox",
      "calendar",
      "mornings",
      "reminders",
      "grunt_work",
      "tools",
    ]);
    expect(needOptions.some((o) => o.value === OTHER_NEED_OPTION.value)).toBe(
      false,
    );
  });

  it("can submit on typed words alone, but not on blank ones", () => {
    const typed = apply(initialState, {
      type: "setOtherNeed",
      value: "chasing invoices",
    });
    expect(canSubmitNeeds(typed)).toBe(true);
    expect(canSubmitNeeds({ ...typed, otherNeed: "   " })).toBe(false);
  });
});

const transcriptText = (message: Message): string[] =>
  message.type === "bot" ? message.lines : [message.content];

describe("transcript", () => {
  it("shows the profession label and the selected need labels", () => {
    const messages = getMessages({
      responses: answeredQuestions.responses,
      questionIndex: answeredQuestions.questionIndex,
      selectedNeeds: answeredQuestions.selectedNeeds,
      otherNeed: "",
    });
    const contents = messages.flatMap(transcriptText);
    expect(contents).toContain("Founder / CEO");
    expect(contents).toContain("Inbox out of control");
  });

  it("acknowledges the job in Q2's opener and appends the typed need", () => {
    const contents = getMessages({
      responses: answeredQuestions.responses,
      questionIndex: answeredQuestions.questionIndex,
      selectedNeeds: answeredQuestions.selectedNeeds,
      otherNeed: "chasing invoices",
    }).flatMap(transcriptText);
    expect(contents.some((c) => c.startsWith("Founder, got it."))).toBe(true);
    expect(contents).toContain("Inbox out of control, chasing invoices");
  });

  it("does not render the Q2 answer before it is submitted", () => {
    const state = apply(
      initialState,
      { type: "answer", field: FIELD_NAMES.PROFESSION, value: "founder" },
      { type: "toggleNeed", value: "inbox" },
    );
    const contents = getMessages({
      responses: state.responses,
      questionIndex: state.questionIndex,
      selectedNeeds: state.selectedNeeds,
      otherNeed: "",
    }).flatMap(transcriptText);
    expect(contents).not.toContain("Inbox out of control");
  });
});
