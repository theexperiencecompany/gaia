// @vitest-environment jsdom
import { fireEvent, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  BrowserLiveInputMessage,
  BrowserMouseMessage,
} from "@/types/features/browserTaskTypes";
import { useLiveInput } from "./useLiveInput";

const FRAME_MS = 16;

/** The live screen under a finger, with the page shown at half its own size. */
function liveScreen() {
  const canvas = document.createElement("canvas");
  const typing = document.createElement("div");
  canvas.getBoundingClientRect = () => new DOMRect(0, 0, 400, 600);
  const sent: BrowserLiveInputMessage[] = [];
  const onTap = vi.fn();
  renderHook(() =>
    useLiveInput({
      canvasRef: { current: canvas },
      typing,
      cssSizeRef: { current: { w: 800, h: 1200 } },
      send: (message) => sent.push(message),
      onTap,
      enabled: true,
    }),
  );
  const mouse = (event: string) =>
    sent.filter(
      (message): message is BrowserMouseMessage =>
        message.type === "mouse" && message.event === event,
    );
  return {
    onTap,
    presses: () => mouse("mousePressed").length,
    scrolled: () =>
      Math.round(
        mouse("mouseWheel").reduce((sum, m) => sum + (m.deltaY ?? 0), 0),
      ),
    touch: (y: number) =>
      fireEvent.touchStart(canvas, { touches: [{ clientX: 200, clientY: y }] }),
    lift: () => fireEvent.touchEnd(canvas, { touches: [] }),
    /** Slide the finger up by `step` each frame. */
    drag: (from: number, step: number, frames: number) => {
      for (let i = 1; i <= frames; i++) {
        vi.advanceTimersByTime(FRAME_MS);
        fireEvent.touchMove(canvas, {
          touches: [{ clientX: 200, clientY: from - i * step }],
        });
      }
    },
  };
}

describe("scrolling the live page with a finger", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("keeps gliding after a flick, slowing to a stop", () => {
    const screen = liveScreen();
    screen.touch(500);
    screen.drag(500, 20, 5);
    screen.lift();
    vi.advanceTimersByTime(FRAME_MS);
    const underFinger = screen.scrolled();

    vi.advanceTimersByTime(200);
    const early = screen.scrolled() - underFinger;
    vi.advanceTimersByTime(200);
    const later = screen.scrolled() - underFinger - early;
    vi.advanceTimersByTime(5000);
    const rest = screen.scrolled();

    expect(early).toBeGreaterThan(200);
    expect(later).toBeGreaterThan(0);
    expect(later).toBeLessThan(early);
    vi.advanceTimersByTime(1000);
    expect(screen.scrolled()).toBe(rest);
  });

  it("stops where the finger left it when the finger had come to rest", () => {
    const screen = liveScreen();
    screen.touch(500);
    screen.drag(500, 20, 5);
    vi.advanceTimersByTime(200);
    screen.lift();
    vi.advanceTimersByTime(2000);

    // 100px of finger over a page shown at half size.
    expect(screen.scrolled()).toBe(200);
  });

  it("stops under a finger put down on it, which is not a tap", () => {
    const screen = liveScreen();
    screen.touch(500);
    screen.drag(500, 20, 5);
    screen.lift();
    vi.advanceTimersByTime(100);

    screen.touch(300);
    const caught = screen.scrolled();
    vi.advanceTimersByTime(50);
    screen.lift();
    vi.advanceTimersByTime(2000);

    expect(screen.scrolled()).toBe(caught);
    expect(screen.onTap).not.toHaveBeenCalled();
    expect(screen.presses()).toBe(0);
  });

  it("takes the next tap as a tap once the glide is over", () => {
    const screen = liveScreen();
    screen.touch(500);
    screen.drag(500, 20, 5);
    screen.lift();
    vi.advanceTimersByTime(5000);

    screen.touch(300);
    screen.lift();

    expect(screen.onTap).toHaveBeenCalledOnce();
    expect(screen.presses()).toBe(1);
  });
});
