// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  LIVE_CLICK_RING_MS,
  LIVE_CURSOR_IDLE_MS,
  LIVE_VIEW_LINK_LAPSED_CLOSE_CODE,
  LIVE_VIEW_SESSION_GONE_CLOSE_CODE,
} from "../constants";
import { useLiveBrowser } from "./useLiveBrowser";

class FakeSocket {
  static readonly OPEN = 1;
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

  it("redials a first drop at once, and waits between the tries after it", () => {
    renderHook(() => useLiveBrowser("wss://api/live/s1", false));

    act(() => FakeSocket.opened[0].closeFromServer(1006));
    act(() => vi.advanceTimersByTime(0));
    expect(FakeSocket.opened).toHaveLength(2);

    act(() => FakeSocket.opened[1].closeFromServer(1006));
    act(() => vi.advanceTimersByTime(1000));
    expect(FakeSocket.opened).toHaveLength(2);
    act(() => vi.advanceTimersByTime(1000));
    expect(FakeSocket.opened).toHaveLength(3);
  });

  it("calls a link that stops answering lost, not over, and dials again when asked", () => {
    const { result } = renderHook(() =>
      useLiveBrowser("wss://api/live/s1", false),
    );
    const dropAll = () => {
      for (let i = 0; i < 10; i++) {
        act(() => FakeSocket.opened.at(-1)?.closeFromServer(1006));
        act(() => vi.runAllTimers());
      }
    };

    dropAll();
    expect(result.current.status).toBe("lost");
    const dials = FakeSocket.opened.length;

    act(() => result.current.redial());
    expect(FakeSocket.opened).toHaveLength(dials + 1);
    expect(result.current.status).toBe("connecting");

    // A fresh set of tries, not the last of the old ones.
    act(() => FakeSocket.opened.at(-1)?.closeFromServer(1006));
    expect(result.current.status).toBe("connecting");
  });

  // A host that was down took each socket and dropped it, so the page dialled it every second for good.
  it("gives up on a host that takes the socket and never sends a picture", () => {
    const { result } = renderHook(() =>
      useLiveBrowser("wss://api/live/s1", false),
    );

    for (let i = 0; i < 10; i++) {
      act(() => FakeSocket.opened.at(-1)?.onopen?.());
      act(() => FakeSocket.opened.at(-1)?.closeFromServer(1006));
      act(() => vi.runAllTimers());
    }

    expect(result.current.status).toBe("lost");
    expect(FakeSocket.opened).toHaveLength(4);
  });

  it("has a fresh set of tries once a picture has come", () => {
    const { result } = renderHook(() =>
      useLiveBrowser("wss://api/live/s1", false),
    );

    for (let i = 0; i < 10; i++) {
      const socket = FakeSocket.opened.at(-1);
      act(() => socket?.onopen?.());
      act(() =>
        socket?.onmessage?.(
          new MessageEvent("message", {
            data: JSON.stringify({ type: "frame", seq: 1, data: "" }),
          }),
        ),
      );
      act(() => socket?.closeFromServer(1006));
      act(() => vi.runAllTimers());
    }

    expect(result.current.status).toBe("connecting");
  });

  it("gives the user's mouse the shape the page draws under it", () => {
    const { result } = renderHook(() =>
      useLiveBrowser("wss://api/live/s1", true),
    );
    const canvas = document.createElement("canvas");
    result.current.canvasRef.current = canvas;

    act(() =>
      FakeSocket.opened[0].onmessage?.(
        new MessageEvent("message", {
          data: JSON.stringify({ type: "pointer", shape: "pointer" }),
        }),
      ),
    );

    expect(canvas.style.cursor).toBe("pointer");

    // A redialled host starts again from the arrow, and says nothing until that changes.
    act(() => FakeSocket.opened[0].onopen?.());
    expect(canvas.style.cursor).toBe("");
  });

  it("settles lapsed at once, never redialling, when the link ran out on a waiting step", () => {
    const { result } = renderHook(() =>
      useLiveBrowser("wss://api/live/code", true),
    );

    act(() =>
      FakeSocket.opened[0].closeFromServer(LIVE_VIEW_LINK_LAPSED_CLOSE_CODE),
    );
    act(() => vi.runAllTimers());

    expect(FakeSocket.opened).toHaveLength(1);
    expect(result.current.status).toBe("lapsed");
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

  it("asks for the page at the screen's own size and sharpness, again after a redial", () => {
    vi.stubGlobal("devicePixelRatio", 2.625);
    const { result } = renderHook(() =>
      useLiveBrowser("wss://api/live/s1?t=a", true),
    );
    const open = (socket: FakeSocket) => {
      socket.readyState = 1;
      act(() => socket.onopen?.());
    };
    const sizes = (socket: FakeSocket) =>
      socket.send.mock.calls
        .map(([raw]) => JSON.parse(raw as string))
        .filter((message) => message.type === "viewport");
    const size = { type: "viewport", width: 390, height: 700, scale: 2.625 };

    open(FakeSocket.opened[0]);
    act(() => result.current.fitTo(390, 700));
    expect(sizes(FakeSocket.opened[0])).toEqual([size]);

    act(() => FakeSocket.opened[0].closeFromServer(1006));
    act(() => vi.runAllTimers());
    open(FakeSocket.opened[1]);
    expect(sizes(FakeSocket.opened[1])).toEqual([size]);
  });

  describe("telling the host what it drew", () => {
    // jsdom decodes no pictures: the test says when each one loads or fails.
    let picture: { onload: (() => void) | null; onerror: (() => void) | null };

    beforeEach(() => {
      vi.stubGlobal(
        "Image",
        class {
          onload: (() => void) | null = null;
          onerror: (() => void) | null = null;
          src = "";
          naturalWidth = 390;
          naturalHeight = 700;
          constructor() {
            picture = this;
          }
        },
      );
    });

    function connected() {
      renderHook(() => useLiveBrowser("wss://api/live/s1?t=a", false));
      const socket = FakeSocket.opened[0];
      socket.readyState = 1;
      act(() => socket.onopen?.());
      const frame = (seq?: number) =>
        act(() =>
          socket.onmessage?.({
            data: JSON.stringify({ type: "frame", data: "", seq }),
          } as MessageEvent<string>),
        );
      const drawn = () =>
        socket.send.mock.calls
          .map(([raw]) => JSON.parse(raw as string))
          .filter((message) => message.type === "drawn")
          .map((message) => message.seq);
      return { frame, drawn };
    }

    it("asks to be paced as soon as it connects", () => {
      expect(connected().drawn()).toEqual([0]);
    });

    it("names a frame only once its picture is on screen", () => {
      const { frame, drawn } = connected();

      frame(1);
      expect(drawn()).toEqual([0]);
      act(() => picture.onload?.());

      expect(drawn()).toEqual([0, 1]);
    });

    it("names the newest frame when one replaced another before it drew", () => {
      const { frame, drawn } = connected();

      frame(1);
      frame(2);
      act(() => picture.onload?.());

      expect(drawn()).toEqual([0, 2]);
    });

    it("moves past a picture that cannot be decoded, or the stream would stall", () => {
      const { frame, drawn } = connected();

      frame(1);
      act(() => picture.onerror?.());

      expect(drawn()).toEqual([0, 1]);
    });

    it("answers nothing to a host that does not number its frames", () => {
      const { frame, drawn } = connected();

      frame();
      act(() => picture.onload?.());

      expect(drawn()).toEqual([0]);
    });
  });
});
