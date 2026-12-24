import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { OnboardingFlow } from "./components/OnboardingFlow";
import { ONBOARDING_PREVIEWS } from "./dev/onboarding-previews";
import { useFakePorts } from "./dev/useFakePorts";

const AT_ONCE_MS = 300;
const TYPED_OUT_MS = 8_000;

function Flow({ id }: { id: string }) {
  const preview = ONBOARDING_PREVIEWS.find((each) => each.id === id);
  if (!preview) throw new Error(`the ${id} preview is gone`);
  return <OnboardingFlow ports={useFakePorts(preview, () => undefined)} />;
}

async function pass(ms: number) {
  for (let gone = 0; gone < ms; gone += 100)
    await act(() => vi.advanceTimersByTimeAsync(100));
}

async function open(id: string) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Flow id={id} />
    </QueryClientProvider>,
  );
  await pass(AT_ONCE_MS);
}

describe("opening onboarding", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("shows the question they were at with its answers, typing nothing again", async () => {
    await open("q3");
    expect(screen.getByTestId("option-friend")).toBeTruthy();
  });

  it("asks the first question afresh each time, also right after someone finished it", async () => {
    for (const _person of ["first", "next"]) {
      await open("q1");
      expect(screen.queryByTestId("option-founder")).toBeNull();
      await pass(TYPED_OUT_MS);
      expect(screen.getByTestId("option-founder")).toBeTruthy();
      cleanup();
    }
  });
});
