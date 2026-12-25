// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { LIVE_FIT_SETTLE_MS } from "../constants";
import { useFitToScreen } from "./useFitToScreen";

let resize: () => void;

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(callback: () => void) {
        resize = callback;
      }
      observe = vi.fn();
      disconnect = vi.fn();
    },
  );
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("gives the page its size at once, and a turn of the phone once it has settled", () => {
  const fitTo = vi.fn();
  const screen = document.createElement("div");
  let size = { width: 412, height: 700 };
  Object.defineProperty(screen, "clientWidth", { get: () => size.width });
  Object.defineProperty(screen, "clientHeight", { get: () => size.height });
  const { result } = renderHook(() => useFitToScreen(fitTo, true));
  act(() => result.current(screen));

  resize();
  expect(fitTo.mock.calls).toEqual([[412, 700]]);

  size = { width: 600, height: 500 };
  resize();
  size = { width: 700, height: 400 };
  resize();
  expect(fitTo).toHaveBeenCalledOnce();
  vi.advanceTimersByTime(LIVE_FIT_SETTLE_MS);
  expect(fitTo.mock.calls).toEqual([
    [412, 700],
    [700, 400],
  ]);
});
