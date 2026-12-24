import { usePaceStore } from "@gaia/shared/onboarding/state/paceStore";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { OnboardingFlow } from "./components/OnboardingFlow";
import { ONBOARDING_PREVIEWS } from "./dev/onboarding-previews";
import { useFakePorts } from "./dev/useFakePorts";
import type { ReachPort } from "./onboarding-ports";

const preview = ONBOARDING_PREVIEWS.find(({ id }) => id === "reach");
const onFinished = vi.fn();

function Flow({ reach }: { reach: ReachPort }) {
  if (!preview) throw new Error("the reach preview is gone");
  const ports = useFakePorts(preview, () => undefined);
  return <OnboardingFlow ports={{ ...ports, reach, onFinished }} />;
}

async function pass(ms: number) {
  for (let gone = 0; gone < ms; gone += 100)
    await act(() => vi.advanceTimersByTimeAsync(100));
}

async function open(answers: Partial<ReachPort>) {
  const reach: ReachPort = {
    canAsk: vi.fn(async () => true),
    accept: vi.fn(async () => undefined),
    decline: vi.fn(async () => undefined),
    ...answers,
  };
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Flow reach={reach} />
    </QueryClientProvider>,
  );
  await pass(4_000);
  return reach;
}
async function tap(target: HTMLElement) {
  fireEvent.click(target);
  await pass(3_000);
}

describe("the last question, whether GAIA may reach them", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    usePaceStore.getState().reset();
    onFinished.mockClear();
  });
  afterEach(() => vi.useRealTimers());

  it("opens the system's prompt on yes, then the first chat", async () => {
    const reach = await open({});
    await tap(screen.getByTestId("onboarding-reach-yes"));
    expect(reach.accept).toHaveBeenCalledOnce();
    expect(reach.decline).not.toHaveBeenCalled();
    expect(onFinished).toHaveBeenCalledOnce();
  });

  it("records not now without the system's prompt, then opens the first chat", async () => {
    const reach = await open({});
    await tap(screen.getByText("Not now"));
    expect(reach.decline).toHaveBeenCalledOnce();
    expect(reach.accept).not.toHaveBeenCalled();
    expect(onFinished).toHaveBeenCalledOnce();
  });

  it("waits while they look at the system's prompt, and cannot be answered twice", async () => {
    const reach = await open({
      accept: vi.fn(() => new Promise<void>(() => undefined)),
    });
    await tap(screen.getByTestId("onboarding-reach-yes"));
    expect(screen.queryByTestId("onboarding-reach-yes")).toBeNull();
    expect(screen.queryByText("Not now")).toBeNull();
    expect(reach.decline).not.toHaveBeenCalled();
    expect(onFinished).not.toHaveBeenCalled();
  });

  it("goes on to the first chat when this phone could not be registered", async () => {
    await open({ accept: () => Promise.reject(new Error("offline")) });
    await tap(screen.getByTestId("onboarding-reach-yes"));
    expect(onFinished).toHaveBeenCalledOnce();
  });

  it.each([
    ["the system would not ask", async () => false],
    ["the phone cannot tell", () => Promise.reject(new Error("no module"))],
  ])("is skipped, and nothing recorded, when %s", async (_why, canAsk) => {
    const reach = await open({ canAsk });
    expect(screen.queryByTestId("onboarding-reach-yes")).toBeNull();
    await tap(screen.getByTestId("onboarding-finish"));
    expect(onFinished).toHaveBeenCalledOnce();
    expect(reach.accept).not.toHaveBeenCalled();
    expect(reach.decline).not.toHaveBeenCalled();
  });
});
