// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/** As much of a LiveKit room as joining needs. As in the real one, leaving stops its microphone for good. */
const FakeRoom = vi.hoisted(
  () =>
    class {
      static made: InstanceType<typeof FakeRoom>[] = [];
      isMicOpen = false;
      wasAsked = false;
      opened: (() => void) | undefined;
      remoteParticipants = new Map([["gaia", {}]]);
      localParticipant = {
        once: (_event: string, opened: () => void) => {
          this.opened = opened;
        },
        setMicrophoneEnabled: vi.fn(async () => {
          if (this.wasAsked) return;
          this.wasAsked = true;
          this.isMicOpen = true;
          this.opened?.();
        }),
      };
      connect = vi.fn(async () => undefined);
      startAudio = vi.fn(async () => undefined);
      on = vi.fn();
      off = vi.fn();
      disconnect = vi.fn(async () => {
        this.isMicOpen = false;
      });
      constructor() {
        FakeRoom.made.push(this);
      }
    },
);
const track = vi.hoisted(() => vi.fn());

vi.mock("livekit-client", async (original) => ({
  ...(await original<typeof import("livekit-client")>()),
  Room: FakeRoom,
}));
vi.mock("@/lib/analytics", () => ({ track }));
vi.mock("@/features/chat/voice/hooks/useConnectionDetails", () => ({
  default: () => ({
    existingOrRefreshConnectionDetails: async () => ({
      serverUrl: "ws://room",
      participantToken: "token",
    }),
  }),
}));

import { useCallRoom } from "./useCallRoom";

const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={new QueryClient()}>
    {children}
  </QueryClientProvider>
);
const sent = (event: string) =>
  track.mock.calls.filter(([name]) => name === event).length;

beforeEach(() => {
  FakeRoom.made = [];
  track.mockClear();
});
afterEach(cleanup);

describe("joining a call", () => {
  it("leaves the room it is in with an open microphone, even when React runs its effects twice", async () => {
    const { result } = renderHook(() => useCallRoom(vi.fn()), {
      wrapper,
      reactStrictMode: true,
    });
    await waitFor(() => expect(result.current.canHear).toBe(true));

    expect(FakeRoom.made.at(-1)).toBe(result.current.room);
    expect(FakeRoom.made.at(-1)?.isMicOpen).toBe(true);
  });

  it("counts one stop for each call that was joined", async () => {
    const { unmount } = renderHook(() => useCallRoom(vi.fn()), {
      wrapper,
      reactStrictMode: true,
    });
    await waitFor(() => expect(sent("voice:mode_started")).toBeGreaterThan(0));
    expect(sent("voice:mode_stopped")).toBe(0);

    unmount();
    expect(sent("voice:mode_stopped")).toBe(1);
  });
});
