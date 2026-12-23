// @vitest-environment jsdom
/** Endpoints that need a session are never asked for a signed-out visitor on a marketing page. */

import { ApiError } from "@shared/api";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { get, listTasks, post } = vi.hoisted(() => ({
  get: vi.fn(),
  listTasks: vi.fn(),
  post: vi.fn(),
}));

vi.mock("@/features/tasks/api/tasksApi", () => ({
  tasksApi: { list: () => listTasks() },
}));

vi.mock("@/lib/api/typed", () => ({
  api: {
    get: (...args: unknown[]) => get(...args),
    post: (...args: unknown[]) => post(...args),
  },
}));

import { CURRENT_USER_QUERY_KEY } from "@/features/auth/hooks/useCurrentUser";
import { useUrlMetadata } from "@/features/chat/hooks/useUrlMetadata";
import { useTasks } from "@/features/tasks/hooks/useTasks";

const SIGNED_IN_USER = {
  user_id: "6812f0b3c9a14e2b7d5a91cc",
  email: "a@b.co",
  name: "A",
};
const LINK = "https://example.com/post";

function wrapperFor(signedIn: boolean, queryClient = new QueryClient()) {
  if (signedIn)
    queryClient.setQueryData(CURRENT_USER_QUERY_KEY, SIGNED_IN_USER);
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 1200));

beforeEach(() => {
  vi.clearAllMocks();
  listTasks.mockResolvedValue({ tasks: [], has_more: false });
  post.mockResolvedValue({ results: { [LINK]: { url: LINK } } });
  get.mockResolvedValue({ url: LINK });
});

describe("session-only queries", () => {
  it("lists no tasks for a signed-out visitor", async () => {
    renderHook(() => useTasks({ search: "", includeDone: false }), {
      wrapper: wrapperFor(false),
    });
    await settle();
    expect(listTasks).not.toHaveBeenCalled();
  });

  it("lists a signed-in user's tasks", async () => {
    renderHook(() => useTasks({ search: "", includeDone: false }), {
      wrapper: wrapperFor(true),
    });
    await waitFor(() => expect(listTasks).toHaveBeenCalledTimes(1));
  });

  it("asks the public link preview, never the session one, for a signed-out visitor", async () => {
    renderHook(() => useUrlMetadata(LINK), { wrapper: wrapperFor(false) });
    await waitFor(() =>
      expect(get).toHaveBeenCalledWith(
        "/api/v1/link-preview",
        expect.anything(),
      ),
    );
    expect(get).toHaveBeenCalledWith(
      "/api/v1/link-preview",
      expect.objectContaining({ query: { url: LINK } }),
    );
    await settle();
    expect(post).not.toHaveBeenCalled();
  });

  it("asks no link preview for a signed-out visitor's email address", async () => {
    renderHook(() => useUrlMetadata("ada@example.org"), {
      wrapper: wrapperFor(false),
    });
    await settle();
    expect(get).not.toHaveBeenCalledWith(
      "/api/v1/link-preview",
      expect.anything(),
    );
    expect(post).not.toHaveBeenCalled();
  });

  it("asks a signed-in user's link preview", async () => {
    renderHook(() => useUrlMetadata(LINK), { wrapper: wrapperFor(true) });
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1), {
      timeout: 3000,
    });
  });

  it("does not reuse a signed-out link preview once the reader signs in", async () => {
    const queryClient = new QueryClient();
    get.mockImplementation((path: string) =>
      path === "/api/v1/link-preview"
        ? Promise.reject(new ApiError("not previewable", 400))
        : Promise.resolve({}),
    );
    const { result, rerender } = renderHook(() => useUrlMetadata(LINK), {
      wrapper: wrapperFor(false, queryClient),
    });
    await waitFor(() => expect(result.current.data).toBeNull());
    expect(post).not.toHaveBeenCalled();

    queryClient.setQueryData(CURRENT_USER_QUERY_KEY, SIGNED_IN_USER);
    rerender();

    await waitFor(() => expect(post).toHaveBeenCalledTimes(1), {
      timeout: 3000,
    });
  });
});
