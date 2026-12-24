// @vitest-environment jsdom
import { useTypedLines } from "@shared/onboarding/hooks/useTypedLines";
import { usePaceStore } from "@shared/onboarding/state/paceStore";
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const KEY = "q-1";
const isDone = () => usePaceStore.getState().done[KEY] === true;

describe("useTypedLines", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    usePaceStore.getState().reset();
  });
  afterEach(() => vi.useRealTimers());

  it("counts a turn as said again when a second run forgets it while it is showing", () => {
    usePaceStore.getState().markDone(KEY);
    renderHook(() => useTypedLines(2, KEY, false));

    act(() => usePaceStore.getState().reset());

    expect(isDone()).toBe(true);
  });

  it("keeps typing, even when still, until there is something to say", () => {
    const { result, rerender } = renderHook(
      ({ lines }: { lines: number | null }) => useTypedLines(lines, KEY, true),
      { initialProps: { lines: null as number | null } },
    );
    act(() => vi.advanceTimersByTime(10_000));
    expect(result.current).toBe("typing");
    expect(isDone()).toBe(false);

    rerender({ lines: 1 });
    expect(result.current).toBe("done");
    expect(isDone()).toBe(true);
  });

  it("types a slowed-down turn that many times longer", () => {
    const { result } = renderHook(() => useTypedLines(1, KEY, false, 5));

    act(() => vi.advanceTimersByTime(2_000));
    expect(result.current).toBe("typing");
    act(() => vi.advanceTimersByTime(200));
    expect(result.current).toBe("landing");
  });
});
