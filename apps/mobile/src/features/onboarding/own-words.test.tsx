import { FIELD_NAMES } from "@gaia/shared/onboarding/questions";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { keyboard } from "../../../test/stubs/keyboard";
import { OnboardingFlow } from "./components/OnboardingFlow";
import type { OnboardingPreview } from "./dev/onboarding-previews";
import { useFakePorts } from "./dev/useFakePorts";

const Q1: OnboardingPreview = {
  id: "job",
  title: "",
  draft: { questionIndex: 0 },
};
const Q2: OnboardingPreview = {
  id: "needs",
  title: "",
  draft: {
    responses: { [FIELD_NAMES.PROFESSION]: "founder" },
    questionIndex: 1,
  },
};
const Q3: OnboardingPreview = {
  id: "source",
  title: "",
  draft: {
    responses: { [FIELD_NAMES.PROFESSION]: "founder" },
    questionIndex: 2,
    selectedNeeds: ["inbox"],
  },
};

function Onboarding({ preview }: { preview: OnboardingPreview }) {
  return <OnboardingFlow ports={useFakePorts(preview, () => undefined)} />;
}

/** Lets time go by in steps, so what each moment shows is drawn before the next. */
async function pass(ms: number) {
  for (let gone = 0; gone < ms; gone += 100)
    await act(() => vi.advanceTimersByTimeAsync(100));
}

/** Opens onboarding at a question. */
async function ask(preview: OnboardingPreview) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Onboarding preview={preview} />
    </QueryClientProvider>,
  );
  await pass(100);
}
const isBoxShown = () =>
  screen.getByTestId("onboarding-own-words").closest("[aria-hidden=true]") ===
  null;

async function tap(testID: string) {
  await act(async () => {
    fireEvent.click(screen.getByTestId(testID));
  });
  await pass(1_000);
}

const QUESTIONS = [
  ["question 1", Q1, "option-other", "option-sales"],
  ["question 2", Q2, "option-something_else", "option-reminders"],
] as const;

describe("an answer in their own words", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  it.each(QUESTIONS)(
    "opens the box in place of the answers on %s when no keyboard comes",
    async (_name, preview, other, anAnswer) => {
      await ask(preview);
      expect(screen.queryByTestId(anAnswer)).not.toBeNull();
      expect(isBoxShown()).toBe(false);
      await tap(other);
      expect(isBoxShown()).toBe(true);
      expect(screen.queryByTestId(anAnswer)).toBeNull();
    },
  );

  // Showing the box once moved it to another native parent, which took its keyboard away.
  it.each(QUESTIONS)(
    "keeps the box and its keyboard on %s when the keyboard comes",
    async (_name, preview, other, anAnswer) => {
      keyboard.comesWhenAsked = true;
      await ask(preview);
      await tap(other);
      expect(isBoxShown()).toBe(true);
      expect(screen.queryByTestId(anAnswer)).toBeNull();
      expect(keyboard.isUp).toBe(true);
    },
  );

  it.each(QUESTIONS)(
    "keeps the box on %s when iOS takes the keyboard away",
    async (_name, preview, other, anAnswer) => {
      keyboard.comesWhenAsked = true;
      await ask(preview);
      await tap(other);
      await act(async () => keyboard.dismiss());
      await pass(1_000);
      expect(isBoxShown()).toBe(true);
      expect(screen.queryByTestId(anAnswer)).toBeNull();
    },
  );

  it.each([
    ["question 1", Q1, "option-other", "What do you do?"],
    [
      "question 2",
      Q2,
      "option-something_else",
      "What else should I take over?",
    ],
  ] as const)(
    "shows the hint in the empty box on %s",
    async (_name, preview, other, hint) => {
      await ask(preview);
      await tap(other);
      expect(screen.queryByPlaceholderText(hint)).not.toBeNull();
    },
  );

  it("shows question 2's hint when they come back to it from question 3", async () => {
    await ask(Q3);
    await tap("onboarding-back");
    await tap("option-something_else");
    expect(
      screen.queryByPlaceholderText("What else should I take over?"),
    ).not.toBeNull();
  });

  it("brings the answers back when they put the keyboard away with nothing written", async () => {
    keyboard.comesWhenAsked = true;
    await ask(Q1);
    await tap("option-other");
    await act(async () => {
      fireEvent.click(screen.getByText("What do you do?"));
    });
    await pass(1_000);
    expect(isBoxShown()).toBe(false);
    expect(screen.queryByTestId("option-sales")).not.toBeNull();
  });

  it("keeps what is written when they put the keyboard away", async () => {
    keyboard.comesWhenAsked = true;
    await ask(Q1);
    await tap("option-other");
    fireEvent.change(screen.getByTestId("onboarding-own-words"), {
      target: { value: "I keep bees" },
    });
    await act(async () => {
      fireEvent.click(screen.getByText("What do you do?"));
    });
    await pass(1_000);
    expect(isBoxShown()).toBe(true);
  });

  it("becomes their answer when they send it, and the next question comes", async () => {
    await ask(Q1);
    await tap("option-other");
    fireEvent.change(screen.getByTestId("onboarding-own-words"), {
      target: { value: "I keep bees" },
    });
    await tap("onboarding-own-words-send");
    expect(isBoxShown()).toBe(false);
    expect(screen.queryByTestId("option-inbox")).not.toBeNull();
  });
});
