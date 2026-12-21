// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  LIVE_CLICK_RING_MS,
  LIVE_CURSOR_IDLE_MS,
  LIVE_VIEW_SESSION_GONE_CLOSE_CODE,
} from "../constants";
import { useLiveBrowser } from "./useLiveBrowser";

class FakeSocket {
  static opened: FakeSocket[] = [];
  readonly url: string;
  readyState = 0;
  onopen: (() => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;
  onmessage: ((event: MessageEvent<string>) => void) | null = null;

  constructor(url: string) {
    this.url = url;
    FakeSocket.opened.push(this);
  }

  readonly send = vi.fn();
  readonly close = vi.fn();

  closeFromServer(code: number) {
    this.onclose?.({ code });
  }
}

describe("useLiveBrowser", () => {
  beforeEach(() => {
    FakeSocket.opened = [];
    vi.useFakeTimers();
    vi.stubGlobal("WebSocket", FakeSocket);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("asks for a fresh link and redials when the socket drops", () => {
    const onDropped = vi.fn();
    const { result } = renderHook(() =>
      useLiveBrowser("wss://api/live/s1?t=a", false, onDropped),
    );

    act(() => FakeSocket.opened[0].closeFromServer(1006));
    act(() => vi.runAllTimers());

    expect(onDropped).toHaveBeenCalledOnce();
    expect(FakeSocket.opened).toHaveLength(2);
    expect(result.current.status).toBe("connecting");
  });

  it("settles closed without asking for a link when the session is gone", () => {
    const onDropped = vi.fn();
    const { result } = renderHook(() =>
      useLiveBrowser("wss://api/live/s1?t=a", false, onDropped),
    );

    act(() =>
      FakeSocket.opened[0].closeFromServer(LIVE_VIEW_SESSION_GONE_CLOSE_CODE),
    );
    act(() => vi.runAllTimers());

    expect(onDropped).not.toHaveBeenCalled();
    expect(FakeSocket.opened).toHaveLength(1);
    expect(result.current.status).toBe("closed");
  });

  it("turns the agent's pointer into page fractions once a frame has told it the page size", () => {
    const { result } = renderHook(() =>
      useLiveBrowser("wss://api/live/s1?t=a", false),
    );
    const socket = FakeSocket.opened[0];
    const say = (message: object) =>
      act(() =>
        socket.onmessage?.({
          data: JSON.stringify(message),
        } as MessageEvent<string>),
      );

    expect(result.current.cursor).toBeNull();
    say({ type: "frame", data: "", cssWidth: 1000, cssHeight: 500 });
    say({ type: "cursor", x: 250, y: 100, clicks: 2, pressed: true });

    expect(result.current.cursor).toEqual({ x: 0.25, y: 0.2 });
    expect(result.current.press).toEqual({ x: 0.25, y: 0.2, clicks: 2 });
  });

  it("drops the pointer once GAIA has not pointed for a while, and not before", () => {
    const { result } = renderHook(() =>
      useLiveBrowser("wss://api/live/s1?t=a", false),
    );
    const socket = FakeSocket.opened[0];
    const point = () =>
      act(() =>
        socket.onmessage?.({
          data: JSON.stringify({
            type: "cursor",
            x: 10,
            y: 10,
            clicks: 0,
            pressed: false,
          }),
        } as MessageEvent<string>),
      );

    point();
    act(() => vi.advanceTimersByTime(LIVE_CURSOR_IDLE_MS - 1));
    expect(result.current.cursor).not.toBeNull();

    point();
    act(() => vi.advanceTimersByTime(LIVE_CURSOR_IDLE_MS - 1));
    expect(result.current.cursor).not.toBeNull();

    act(() => vi.advanceTimersByTime(1));
    expect(result.current.cursor).toBeNull();
  });

  it("keeps a press for the length of its ring only, so a surface mounted later never replays it", () => {
    const { result } = renderHook(() =>
      useLiveBrowser("wss://api/live/s1?t=a", false),
    );
    const socket = FakeSocket.opened[0];
    act(() =>
      socket.onmessage?.({
        data: JSON.stringify({
          type: "cursor",
          x: 10,
          y: 10,
          clicks: 1,
          pressed: true,
        }),
      } as MessageEvent<string>),
    );
    expect(result.current.press).toMatchObject({ clicks: 1 });

    act(() => vi.advanceTimersByTime(LIVE_CLICK_RING_MS));

    expect(result.current.press).toBeNull();
    expect(result.current.cursor).not.toBeNull();
  });
});
