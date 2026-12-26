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

/** One picture as the host sends it, of a page this large. */
function picture(seq: number, width = 1000, height = 500): ArrayBuffer {
  const header = new TextEncoder().encode(
    JSON.stringify({ type: "picture", seq, y: 0, width, height }),
  );
  const message = new Uint8Array(4 + header.length + 1);
  new DataView(message.buffer).setUint32(0, header.length);
  message.set(header, 4);
  return message.buffer;
}

class FakeSocket {
  static readonly OPEN = 1;
  static opened: FakeSocket[] = [];
  readonly url: string;
  readyState = 0;
  onopen: (() => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;
  onmessage: ((event: MessageEvent<string | ArrayBuffer>) => void) | null =
    null;

  constructor(url: string) {
    this.url = url;
    FakeSocket.opened.push(this);
  }

  readonly send = vi.fn();
  readonly close = vi.fn();

  async sendPicture(...of: Parameters<typeof picture>) {
    this.onmessage?.(new MessageEvent("message", { data: picture(...of) }));
    await vi.advanceTimersByTimeAsync(0);
  }

  closeFromServer(code: number) {
    this.onclose?.({ code });
  }
}

describe("useLiveBrowser", () => {
  beforeEach(() => {
    FakeSocket.opened = [];
    vi.useFakeTimers();
    vi.stubGlobal("WebSocket", FakeSocket);
    vi.stubGlobal("matchMedia", () => ({ matches: false }));
    vi.stubGlobal("createImageBitmap", async () => ({
      width: 2000,
      height: 1000,
      close: vi.fn(),
    }));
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

  it("has a fresh set of tries once a picture has come", async () => {
    const { result } = renderHook(() =>
      useLiveBrowser("wss://api/live/s1", false),
    );

    for (let i = 0; i < 10; i++) {
      const socket = FakeSocket.opened.at(-1);
      act(() => socket?.onopen?.());
      await act(async () => socket?.sendPicture(1));
      act(() => socket?.closeFromServer(1006));
      act(() => vi.runAllTimers());
    }

    expect(result.current.status).toBe("connecting");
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

  it("turns the agent's pointer into page fractions once a picture has told it the page size", async () => {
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
    await act(async () => socket.sendPicture(1, 1000, 500));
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
    const size = {
      type: "viewport",
      width: 390,
      height: 700,
      scale: 2.625,
      touch: false,
    };

    open(FakeSocket.opened[0]);
    act(() => result.current.fitTo(390, 700));
    expect(sizes(FakeSocket.opened[0])).toEqual([size]);

    act(() => FakeSocket.opened[0].closeFromServer(1006));
    act(() => vi.runAllTimers());
    open(FakeSocket.opened[1]);
    expect(sizes(FakeSocket.opened[1])).toEqual([size]);
  });

  it("shows a page larger than the host draws one scaled up, just as sharp", () => {
    vi.stubGlobal("devicePixelRatio", 1);
    const { result } = renderHook(() => useLiveBrowser("wss://api/1", true));
    const [socket] = FakeSocket.opened;
    socket.readyState = 1;

    act(() => result.current.fitTo(2400, 1200));

    expect(JSON.parse(socket.send.mock.calls[0][0] as string)).toMatchObject({
      width: 1600,
      height: 800,
      scale: 1.5,
    });
  });

  describe("telling the host what it drew", () => {
    function connected() {
      renderHook(() => useLiveBrowser("wss://api/live/s1?t=a", false));
      const [socket] = FakeSocket.opened;
      socket.readyState = 1;
      act(() => socket.onopen?.());
      return socket;
    }
    const drawn = (socket: FakeSocket) =>
      socket.send.mock.calls
        .map(([raw]) => JSON.parse(raw as string))
        .filter((message) => message.type === "drawn")
        .map((message) => message.seq);

    it("asks to be paced as soon as it connects, then names each picture it drew", async () => {
      const socket = connected();
      expect(drawn(socket)).toEqual([0]);

      await act(async () => socket.sendPicture(1));
      await act(async () => socket.sendPicture(2));

      expect(drawn(socket)).toEqual([0, 1, 2]);
    });

    it("moves past a picture that cannot be decoded, or the page would stall", async () => {
      const socket = connected();
      vi.stubGlobal("createImageBitmap", async () => {
        throw new Error("not a picture");
      });

      await act(async () => socket.sendPicture(1));

      expect(drawn(socket)).toEqual([0, 1]);
    });
  });
});
