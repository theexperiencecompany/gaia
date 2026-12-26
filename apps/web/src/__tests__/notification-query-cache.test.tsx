// @vitest-environment jsdom
//
// Covers the two behaviours that used to live in the hand-rolled
// `notificationStore` and are now the query cache's job:
//
//  1. a websocket push must land in the very list the UI renders, and
//  2. a failed mark-as-read must roll the optimistic update back.
//  3. a delivered notification's toast renders its body as markdown.
//
// Both are exercised through the real hooks against a real QueryClient —
// only the network, the websocket transport, toasts and Next's router are
// faked, because those are the boundaries, not the code under test.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import type React from "react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const getNotifications = vi.fn();
const markAsRead = vi.fn();

vi.mock("@/services/api/notifications", () => ({
  NotificationsAPI: {
    getNotifications: (...args: unknown[]) => getNotifications(...args),
    markAsRead: (...args: unknown[]) => markAsRead(...args),
  },
}));

vi.mock("@/lib/toast", () => ({
  toast: {
    success: vi.fn(),
    error: vi.fn(),
    info: vi.fn(),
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
  useParams: () => ({}),
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => "/tasks/t1",
}));

vi.mock("@/services/syncService", () => ({
  batchSyncConversations: vi.fn(),
}));

import { notificationKeys } from "@/features/notification/api/queryKeys";
import { useNotifications } from "@/features/notification/hooks/useNotifications";
import { useNotificationWebSocket } from "@/features/notification/hooks/useNotificationWebSocket";
import { toast } from "@/lib/toast";
import {
  NotificationStatus,
  type NotificationView,
} from "@/types/features/notificationTypes";

function makeNotification(
  id: string,
  status: NotificationStatus = NotificationStatus.DELIVERED,
): NotificationView {
  return {
    id,
    user_id: "user_1",
    source: "test",
    type: "info",
    status,
    channels: [],
    content: { title: `Notification ${id}`, body: "" },
    created_at: new Date().toISOString(),
  } as unknown as NotificationView;
}

function page(notifications: NotificationView[]) {
  return { notifications, total: notifications.length, limit: 100, offset: 0 };
}

function withProviders(ui: React.ReactNode) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>);
  return queryClient;
}

let markAsReadFn: (id: string) => Promise<void>;

function Probe() {
  const { notifications, unreadCount, markAsRead: mark } = useNotifications({});
  useNotificationWebSocket();
  markAsReadFn = mark;
  return (
    <div>
      <span data-testid="ids">{notifications.map((n) => n.id).join(",")}</span>
      <span data-testid="statuses">
        {notifications.map((n) => `${n.id}:${n.status}`).join(",")}
      </span>
      <span data-testid="unread">{String(unreadCount)}</span>
    </div>
  );
}

function emit(event: string, message: unknown) {
  for (const handler of handlers.get(event) ?? []) handler(message);
}

describe("notification query cache", () => {
  beforeEach(() => {
    handlers.clear();
    getNotifications.mockReset();
    markAsRead.mockReset();
  });

  it("re-reads the list from the server when a push says it changed", async () => {
    getNotifications.mockResolvedValue(page([makeNotification("a")]));

    withProviders(<Probe />);
    await waitFor(() => {
      expect(screen.getByTestId("ids").textContent).toBe("a");
    });

    getNotifications.mockResolvedValue(
      page([makeNotification("b"), makeNotification("a")]),
    );
    act(() => {
      emit("notification.delivered", {
        type: "notification.delivered",
        notification: makeNotification("b"),
      });
    });
    await waitFor(() => {
      expect(screen.getByTestId("ids").textContent).toBe("b,a");
    });
    expect(screen.getByTestId("unread").textContent).toBe("2");
  });

  it("shows a read made on another device once the server says so", async () => {
    getNotifications.mockResolvedValue(page([makeNotification("a")]));

    withProviders(<Probe />);
    await waitFor(() => {
      expect(screen.getByTestId("unread").textContent).toBe("1");
    });

    getNotifications.mockResolvedValue(
      page([makeNotification("a", NotificationStatus.READ)]),
    );
    act(() => {
      emit("notification.read", {
        type: "notification.read",
        notification_id: "a",
      });
    });
    await waitFor(() => {
      expect(screen.getByTestId("unread").textContent).toBe("0");
    });
  });

  it("rolls the optimistic mark-as-read back when the request fails", async () => {
    getNotifications
      .mockResolvedValueOnce(page([makeNotification("a")]))
      // The onSettled invalidation refetches; pin it in flight so what the UI
      // shows is the rollback itself and not a fresh server page.
      .mockReturnValue(
        new Promise(() => {
          // Intentionally never settles.
        }),
      );
    markAsRead.mockRejectedValue(new Error("boom"));

    const queryClient = withProviders(<Probe />);
    await waitFor(() => {
      expect(screen.getByTestId("statuses").textContent).toBe("a:delivered");
    });

    await act(async () => {
      await markAsReadFn("a");
    });

    expect(markAsRead).toHaveBeenCalledWith("a");
    // Asserted on the cache, not the DOM: the rendered text is a render behind
    // the rollback here, so a DOM assertion would pass even with no rollback at
    // all — i.e. it could not fail, which is not a test.
    const cached = queryClient.getQueryData<{
      notifications: NotificationView[];
    }>(notificationKeys.list({ limit: 100 }));
    expect(cached?.notifications.map((n) => `${n.id}:${n.status}`)).toEqual([
      "a:delivered",
    ]);
  });
});

// Regression (#2236): a paused workflow's toast showed "[Gmail](https://…)" as literal text.
describe("a delivered notification's toast", () => {
  // Imported on demand; compiling it here outlasts findBy's wait.
  beforeAll(async () => {
    await import("@/features/chat/components/interface/MarkdownRenderer");
  }, 30_000);

  beforeEach(() => {
    handlers.clear();
    getNotifications.mockReset();
    vi.mocked(toast.info).mockReset();
  });

  it("says nothing about the task that is open in front of you", () => {
    getNotifications.mockResolvedValue(page([]));
    withProviders(<Probe />);
    for (const taskId of ["t1", "t2"])
      act(() => {
        emit("notification.delivered", {
          type: "notification.delivered",
          notification: {
            ...makeNotification(taskId),
            details: { kind: "task", task_id: taskId },
          },
        });
      });
    expect(toast.info).toHaveBeenCalledOnce();
  });

  it("renders its body's links as links, not markdown source", async () => {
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
    getNotifications.mockResolvedValue(page([]));
    const reconnect = "https://heygaia.io/integrations?connect=gmail";
    const notice = makeNotification("paused");
    notice.content.body = `Morning digest is paused because Gmail isn't connected. Reconnect [Gmail](${reconnect}) and it'll resume automatically.`;
    const queryClient = withProviders(<Probe />);

    act(() => {
      emit("notification.delivered", {
        type: "notification.delivered",
        notification: notice,
      });
    });

    const [, options] = vi.mocked(toast.info).mock.calls[0];
    render(
      <QueryClientProvider client={queryClient}>
        {options?.description}
      </QueryClientProvider>,
    );
    const link = await screen.findByRole("link", { name: "Gmail" });
    expect(link.getAttribute("href")).toBe(reconnect);
    expect(screen.queryByText(/\[Gmail\]\(/)).toBeNull();
  });
});
