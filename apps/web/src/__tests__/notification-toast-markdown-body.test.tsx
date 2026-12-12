// @vitest-environment jsdom
// Regression (#2236): a paused workflow's toast showed "[Gmail](https://…)" as literal text.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import type React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const info = vi.fn();

vi.mock("@/lib/toast", () => ({
  toast: {
    success: vi.fn(),
    error: vi.fn(),
    info: (...args: unknown[]) => info(...args),
    warning: vi.fn(),
  },
}));

type Handler = (msg: unknown) => void;
const handlers = new Map<string, Set<Handler>>();

vi.mock("@/lib/websocket/WebSocketManager", () => ({
  wsManager: {
    isConnected: true,
    on: (event: string, handler: Handler) => {
      const set = handlers.get(event) ?? new Set<Handler>();
      set.add(handler);
      handlers.set(event, set);
    },
    off: (event: string, handler: Handler) => {
      handlers.get(event)?.delete(handler);
    },
    onError: vi.fn(),
    offError: vi.fn(),
  },
}));

vi.mock("@/features/auth/hooks/useCurrentUser", () => ({
  useCurrentUser: () => ({ email: "test@example.com" }),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => "/c",
}));

vi.mock("@/services/syncService", () => ({
  syncPushedConversations: vi.fn(),
}));

import { useNotificationWebSocket } from "@/features/notification/hooks/useNotificationWebSocket";
import {
  NotificationStatus,
  type NotificationView,
} from "@/types/features/notificationTypes";

const RECONNECT = "https://heygaia.io/integrations?connect=gmail";
const BODY = `Morning digest is paused because Gmail isn't connected. Reconnect [Gmail](${RECONNECT}) and it'll resume automatically.`;

function Listener() {
  useNotificationWebSocket();
  return null;
}

function pausedNotice(): NotificationView {
  return {
    id: "n1",
    user_id: "user_1",
    source: "integration_expired",
    type: "info",
    status: NotificationStatus.DELIVERED,
    channels: [],
    content: { title: "Morning digest", body: BODY, actions: [] },
    created_at: new Date().toISOString(),
  } as unknown as NotificationView;
}

describe("a delivered notification's toast", () => {
  beforeEach(() => {
    handlers.clear();
    info.mockReset();
  });

  it("renders its body's links as links, not markdown source", () => {
    // A link's preview loads once in view (jsdom has no IntersectionObserver).
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        observe = vi.fn();
        unobserve = vi.fn();
        disconnect = vi.fn();
        takeRecords = vi.fn(() => []);
      },
    );
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Listener />
      </QueryClientProvider>,
    );
    act(() => {
      for (const handler of handlers.get("notification.delivered") ?? []) {
        handler({
          type: "notification.delivered",
          notification: pausedNotice(),
        });
      }
    });

    const [, options] = info.mock.calls[0] as [
      string,
      { description: React.ReactNode },
    ];
    render(
      <QueryClientProvider client={new QueryClient()}>
        {options.description}
      </QueryClientProvider>,
    );
    const link = screen.getByRole("link", { name: "Gmail" });
    expect(link.getAttribute("href")).toBe(RECONNECT);
    expect(screen.queryByText(/\[Gmail\]\(/)).toBeNull();
  });
});
