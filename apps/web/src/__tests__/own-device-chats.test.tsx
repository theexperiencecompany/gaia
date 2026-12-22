// @vitest-environment jsdom
/** Chats saved in a browser never outlive a switch to another account. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { calls, clear } = vi.hoisted(() => ({
  calls: [] as string[],
  clear: { fails: false },
}));
vi.mock("@/lib/db/chatDb", () => ({
  db: {
    clearAll: async () => {
      await Promise.resolve();
      if (clear.fails) throw new Error("storage gone");
      calls.push("cleared");
    },
  },
}));
vi.mock("@/services/syncService", () => ({
  batchSyncConversations: async () => {
    calls.push("synced");
  },
}));
vi.mock("@/features/auth/api/authApi", () => ({
  authApi: { fetchUserInfo: () => new Promise(() => undefined) },
}));

import { CURRENT_USER_QUERY_KEY } from "@/features/auth/hooks/useCurrentUser";
import { useOwnDeviceChats } from "@/hooks/useOwnDeviceChats";

function openAppAs(userId: string) {
  const client = new QueryClient();
  client.setQueryData(CURRENT_USER_QUERY_KEY, { user_id: userId });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  renderHook(() => useOwnDeviceChats(), { wrapper });
}

describe("useOwnDeviceChats", () => {
  beforeEach(() => {
    calls.length = 0;
    localStorage.clear();
  });

  it("clears the last account's chats, then loads the new one's", async () => {
    openAppAs("u1");
    expect(calls).toEqual([]);

    openAppAs("u2");

    await waitFor(() => expect(calls).toEqual(["cleared", "synced"]));
  });

  it("tries again on the next load when the clear fails", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    openAppAs("u1");
    clear.fails = true;
    openAppAs("u2");
    await waitFor(() => expect(console.error).toHaveBeenCalled());

    clear.fails = false;
    openAppAs("u2");

    await waitFor(() => expect(calls).toEqual(["cleared", "synced"]));
  });

  it("keeps the chats of an account that signs in again", async () => {
    openAppAs("u1");
    openAppAs("u1");
    await new Promise((resolve) => setTimeout(resolve, 5));

    expect(calls).toEqual([]);
  });
});
