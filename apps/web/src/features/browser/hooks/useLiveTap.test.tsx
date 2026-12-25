// @vitest-environment jsdom
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LiveScreen } from "@/features/chat/components/bubbles/bot/LiveScreen";
import { LIVE_CLICK_RING_MS } from "../constants";
import { useLiveBrowser } from "./useLiveBrowser";

class SilentSocket {
  static readonly OPEN = 1;
  static last: SilentSocket;
  readyState = 1;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  constructor() {
    SilentSocket.last = this;
  }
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

  it("keeps the password keyboard a tap opened while the screen redraws around it", () => {
    render(<Screen />);
    const password = {
      x: 280,
      y: 560,
      width: 100,
      height: 80,
      type: "password",
      inputmode: "",
      autocomplete: "",
    };
    act(() => SilentSocket.last.onopen?.());
    act(() =>
      SilentSocket.last.onmessage?.({
        data: JSON.stringify({ type: "fields", fields: [password] }),
      }),
    );

    touchCanvas();
    act(() => vi.advanceTimersByTime(LIVE_CLICK_RING_MS));

    const keyboard = screen.getByLabelText("Type into the live browser");
    expect(document.activeElement).toBe(keyboard);
    expect((keyboard as HTMLInputElement).type).toBe("password");
  });
});
