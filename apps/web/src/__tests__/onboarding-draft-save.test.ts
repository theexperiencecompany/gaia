// @vitest-environment jsdom
/** Every question's answer reaches the account, so "your answers are saved" is true. */

import { useDraftAnswersSave } from "@shared/onboarding/hooks/useDraftAnswersSave";
import { FIELD_NAMES, questions } from "@shared/onboarding/questions";
import { initialState } from "@shared/onboarding/state/initial";
import type { OnboardingState } from "@shared/onboarding/state/types";
import { renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const save = vi.fn().mockResolvedValue(undefined);

const at = (questionIndex: number): OnboardingState => ({
  ...initialState,
  questionIndex,
  responses: { [FIELD_NAMES.PROFESSION]: "founder" },
  selectedNeeds: ["inbox"],
});

describe("answers are saved as they are given", () => {
  it("sends the profession after Q1 and the picks after Q2, once each", () => {
    save.mockClear();
    const { rerender } = renderHook(
      (state: OnboardingState) => useDraftAnswersSave(state, save),
      { initialProps: at(1) },
    );
    rerender({ ...at(1), selectedNeeds: ["inbox", "tools"] });
    rerender(at(2));
    rerender(at(2));

    expect(save.mock.calls).toEqual([
      [{ profession: "founder" }],
      [{ profession: "founder", needs: ["inbox"] }],
    ]);
  });

  it("leaves the last question to the full save", () => {
    save.mockClear();
    renderHook(() => useDraftAnswersSave(at(questions.length), save));
    renderHook(() => useDraftAnswersSave(at(0), save));

    expect(save).not.toHaveBeenCalled();
  });
});
