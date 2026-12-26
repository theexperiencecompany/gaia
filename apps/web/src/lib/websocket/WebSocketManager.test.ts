import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { wsManager } from "@/lib/websocket/WebSocketManager";

/** A socket the test opens and closes by hand, as slowly as a real one. */
class SlowSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 3;
  static made: SlowSocket[] = [];
  readyState = SlowSocket.CONNECTING;
  onopen?: () => void;
  onmessage?: (event: { data: string }) => void;
  onclose?: (event: { code: number }) => void;
  onerror?: (error: unknown) => void;

  constructor(readonly url: string) {
    SlowSocket.made.push(this);
  }

  open() {
    this.readyState = SlowSocket.OPEN;
    this.onopen?.();
  }

  /** The page asks for it now; closed() is when it has happened. */
  readonly close = vi.fn();

  closed(code = 1000) {
    this.readyState = SlowSocket.CLOSED;
    this.onclose?.({ code });
  }
}

describe("wsManager", () => {
  beforeEach(() => {
    SlowSocket.made = [];
    vi.stubGlobal("WebSocket", SlowSocket);
    wsManager.configure({ url: "ws://localhost/ws" });
  });
  afterEach(() => {
    wsManager.disconnect();
    vi.unstubAllGlobals();
  });

  it("opens no second connection while the first is still being opened", () => {
    wsManager.connect();
    wsManager.connect();
    expect(SlowSocket.made).toHaveLength(1);
  });

  it("keeps the new connection when the one it replaced closes late", () => {
    wsManager.connect();
    wsManager.disconnect();
    wsManager.connect();
    const [old, current] = SlowSocket.made;
    current.open();
    old.closed();
    expect(wsManager.isConnected).toBe(true);
    wsManager.connect();
    expect(SlowSocket.made).toHaveLength(2);
  });
});
