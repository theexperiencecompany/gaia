// @vitest-environment jsdom
import type { HandsFullActivity } from "@shared/sign-in/mascot.types";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { useComposerStore, useInputText } from "@/stores/composerStore";

vi.mock("@/features/mascot/hooks/useMascot", () => ({
  useMascot: () => ({ name: "Pip", skin: "gaia", eye_style: "smooth" }),
}));
vi.mock("@/features/mascot/components/Mascot", () => ({
  Mascot: ({ activity }: { activity: HandsFullActivity }) => (
    <div data-testid="gaia">{activity.mood ?? activity.state}</div>
  ),
}));
// Every letter moves the caret, so every letter has GAIA look elsewhere.
vi.mock("./caret", () => ({
  caretBeside: (box: HTMLTextAreaElement) => box.value.length,
}));

import { GaiaSlot } from "./GaiaSlot";
import { GaiaStage } from "./GaiaStage";
import { useNewChatGaia } from "./useNewChatOpening";

const ASLEEP = {
  greeting: "Still up?",
  line: null,
  activity: { state: "asleep" },
  suggestions: [],
} as const;

function NewChat() {
  const box = useRef<HTMLTextAreaElement>(null);
  const text = useInputText();
  return (
    <>
      <GaiaSlot name="hero" act={useNewChatGaia(ASLEEP, box, false).act} />
      <textarea
        ref={box}
        value={text}
        onChange={({ target }) =>
          useComposerStore.getState().setInputText(target.value)
        }
      />
    </>
  );
}

afterEach(() => {
  cleanup();
  useComposerStore.getState().setInputText("");
});

it("wakes up when it is written to", async () => {
  render(
    <GaiaStage>
      <NewChat />
    </GaiaStage>,
  );
  expect(screen.getByTestId("gaia").textContent).toBe("asleep");
  useComposerStore.getState().setInputText("h");
  await waitFor(() =>
    expect(screen.getByTestId("gaia").textContent).toBe("surprised"),
  );
});

// Regression: its answer to each letter counted as a nested update, and past 50 React dropped letters.
it("never gets in the way of letters that come faster than it can look", async () => {
  render(
    <GaiaStage>
      <NewChat />
    </GaiaStage>,
  );
  const failures: unknown[] = [];
  const onError = (event: ErrorEvent) => failures.push(event.error);
  window.addEventListener("error", onError);
  // As a browser types: outside act, which would let React rest between two letters.
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", false);
  const box = screen.getByRole<HTMLTextAreaElement>("textbox");
  const setValue = Object.getOwnPropertyDescriptor(
    HTMLTextAreaElement.prototype,
    "value",
  )?.set;
  const letters = "a".repeat(120);
  for (let at = 1; at <= letters.length; at += 1) {
    setValue?.call(box, letters.slice(0, at));
    box.dispatchEvent(new Event("input", { bubbles: true }));
    await Promise.resolve();
  }
  vi.unstubAllGlobals();
  window.removeEventListener("error", onError);
  expect(failures).toEqual([]);
  expect(useComposerStore.getState().inputText).toBe(letters);
});
