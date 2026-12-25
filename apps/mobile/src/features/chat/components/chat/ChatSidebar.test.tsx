import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { expect, it, vi } from "vitest";
import { subscriptionStatusQuery } from "@/features/settings/settings-api";
import { ChatSidebar } from "./ChatSidebar";

const get = vi.hoisted(() => vi.fn());
const refresh = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", async (actual) => ({
  ...(await actual<object>()),
  api: { get },
}));
vi.mock("@/features/chat/conversation-sync", () => ({
  useConversationListSync: () => ({
    isRefused: true,
    error: new Error("no Pro"),
    refresh,
  }),
}));
vi.mock("@/features/chat/hooks/useConversationMenu", () => ({
  useConversationMenu: () => ({ sheet: null }),
}));
vi.mock("@shopify/flash-list", () => ({
  FlashList: ({ ListEmptyComponent }: { ListEmptyComponent: ReactNode }) =>
    ListEmptyComponent,
}));
vi.mock("./ConversationSearch", () => ({ ConversationSearch: () => null }));
vi.mock("./ConversationRow", () => ({ ConversationRow: () => null }));
vi.mock("./ProfileMenu", () => ({ ProfileMenu: () => null }));

it("says the chats could not be loaded when the plan that closes them cannot be read", async () => {
  get.mockRejectedValue(new Error("offline"));
  const client = new QueryClient({ defaultOptions: { queries: { retry: 0 } } });
  render(
    <QueryClientProvider client={client}>
      <ChatSidebar
        user={{ id: "ada", email: "ada@example.test", name: "Ada" }}
        onSelectChat={() => undefined}
        onNewChat={() => undefined}
        onClose={() => undefined}
        isOpen
        onAskGaia={() => undefined}
      />
    </QueryClientProvider>,
  );
  expect(await screen.findByTestId("sidebar-failed")).toBeTruthy();
  const retry = screen.getByTestId("note-action");

  get.mockImplementation(async (path: string) =>
    path.includes("subscription") ? { user_id: "ada", plan_type: "free" } : [],
  );
  fireEvent.click(retry);
  expect(refresh).toHaveBeenCalled();
  await waitFor(() =>
    expect(client.getQueryData(subscriptionStatusQuery.queryKey)).toBeTruthy(),
  );
  expect(await screen.findByText("You'll need GAIA Pro to chat.")).toBeTruthy();
});
