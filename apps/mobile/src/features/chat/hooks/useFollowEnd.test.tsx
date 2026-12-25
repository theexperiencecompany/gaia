import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useFollowEnd } from "./useFollowEnd";

const VIEW = 600;

/** A list as the hook sees it: how long the thread is, and where the view stands. */
function openThread() {
  const thread = { length: 2_000, y: 2_000 - VIEW };
  const scrollToEnd = vi.fn(() => {
    thread.y = thread.length - VIEW;
  });
  const listRef = { current: { scrollToEnd } as never };
  const { result, rerender } = renderHook(
    ({ rows }) => useFollowEnd(listRef, rows),
    { initialProps: { rows: ["a"] } },
  );
  const event = (velocity = 0) =>
    ({
      nativeEvent: {
        contentOffset: { x: 0, y: thread.y },
        contentSize: { width: 390, height: thread.length },
        layoutMeasurement: { width: 390, height: VIEW },
        velocity: { x: 0, y: velocity },
      },
    }) as never;
  const props = () => result.current.scrollProps;
  return {
    result,
    scrollToEnd,
    distance: () => thread.length - VIEW - thread.y,
    /** A line of the reply arrives: the text, then the room it takes. */
    grow: (by = 40) =>
      act(() => {
        rerender({ rows: [String(Math.random())] });
        thread.length += by;
        props().onContentSizeChange();
        vi.advanceTimersByTime(200);
      }),
    touch: () => act(() => props().onTouchStart()),
    untouch: () => act(() => props().onTouchEnd()),
    press: () => act(() => props().onScrollBeginDrag()),
    move: (by: number) =>
      act(() => {
        thread.y += by;
        props().onScroll(event());
      }),
    lift: (velocity = 0) => act(() => props().onScrollEndDrag(event(velocity))),
    stop: () => act(() => props().onMomentumScrollEnd()),
  };
}

describe("following a reply as it is written", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("stays at the end while nobody touches it", () => {
    const thread = openThread();
    thread.grow();
    thread.grow(300);
    expect(thread.distance()).toBe(0);
    expect(thread.result.current.hasLeft).toBe(false);
  });

  // Each new line took the thread back from the finger, so a reply could not be scrolled up.
  it("leaves the thread to a finger that has only just begun to pull", () => {
    const thread = openThread();
    thread.press();
    thread.move(-20);
    thread.grow();
    thread.grow();
    expect(thread.distance()).toBe(100);
  });

  // React Native hands a tap to a list that scrolls under it, and the button never hears of it.
  it("stands still under a tap, then catches up", () => {
    const thread = openThread();
    thread.touch();
    thread.grow();
    expect(thread.distance()).toBe(40);
    thread.untouch();
    expect(thread.distance()).toBe(0);
    expect(thread.result.current.hasLeft).toBe(false);
  });

  // iOS says a jump finished too. Answering it with another jump never ended, and React Native
  // gives a tap to a list that has just moved, so no button in an open chat worked.
  it("leaves its own jump to the end at that", () => {
    const thread = openThread();
    thread.grow();
    const jumps = thread.scrollToEnd.mock.calls.length;
    thread.stop();
    expect(thread.scrollToEnd).toHaveBeenCalledTimes(jumps);
  });

  it("does not pull back someone who scrolled up a little", () => {
    const thread = openThread();
    thread.press();
    thread.move(-60);
    thread.lift();
    thread.grow();
    thread.grow();
    expect(thread.distance()).toBe(140);
    expect(thread.result.current.hasLeft).toBe(true);
  });

  it("waits for the glide after a flick", () => {
    const thread = openThread();
    thread.press();
    thread.move(-15);
    thread.lift(-2);
    thread.grow();
    expect(thread.distance()).toBe(55);
    thread.move(-400);
    thread.stop();
    thread.grow();
    expect(thread.distance()).toBe(495);
  });

  it("follows again once they come back to the end", () => {
    const thread = openThread();
    thread.press();
    thread.move(-300);
    thread.lift();
    thread.press();
    thread.move(300);
    thread.lift();
    thread.grow();
    expect(thread.distance()).toBe(0);
    expect(thread.result.current.hasLeft).toBe(false);
  });

  it("follows again from the arrow", () => {
    const thread = openThread();
    thread.press();
    thread.move(-300);
    thread.lift();
    act(() => thread.result.current.goToEnd());
    thread.grow();
    expect(thread.distance()).toBe(0);
  });
});
