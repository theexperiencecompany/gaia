// @vitest-environment jsdom
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LiveScreen } from "@/features/chat/components/bubbles/bot/LiveScreen";
import { LIVE_CLICK_RING_MS } from "../constants";
import { useLiveBrowser } from "./useLiveBrowser";

class SilentSocket {
  static readonly OPEN = 1;
  readonly send = vi.fn();
  readonly close = vi.fn();
}

function Screen() {
  const live = useLiveBrowser("wss://api/live/s1", true);
  return <LiveScreen live={live} interactive />;
}

function touchCanvas(moves: { clientX: number; clientY: number }[] = []) {
  const canvas = document.querySelector("canvas") as HTMLCanvasElement;
  // The page is 1280x800 until a frame says otherwise; shown here at a quarter.
  canvas.getBoundingClientRect = () => new DOMRect(0, 0, 320, 200);
  const at = { clientX: 80, clientY: 150 };
  fireEvent.touchStart(canvas, { touches: [at] });
  for (const move of moves) fireEvent.touchMove(canvas, { touches: [move] });
  fireEvent.touchEnd(canvas, { touches: [] });
}

describe("a tap on the live page", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal("WebSocket", SilentSocket);
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("rings under the finger at once, before the page has answered", () => {
    render(<Screen />);

    touchCanvas();

    expect(screen.getByTestId("live-press").style.left).toBe("25%");
    expect(screen.getByTestId("live-press").style.top).toBe("75%");
  });

  it("stops ringing once the ring has played", () => {
    render(<Screen />);
    touchCanvas();
    expect(screen.getByTestId("live-press")).toBeTruthy();

    act(() => vi.advanceTimersByTime(LIVE_CLICK_RING_MS));

    expect(screen.queryByTestId("live-press")).toBeNull();
  });

  it("does not ring for a drag, which is a scroll", () => {
    render(<Screen />);

    touchCanvas([{ clientX: 80, clientY: 90 }]);

    expect(screen.queryByTestId("live-press")).toBeNull();
  });
});
