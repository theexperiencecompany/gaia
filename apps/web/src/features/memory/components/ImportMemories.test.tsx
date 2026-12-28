// @vitest-environment jsdom
import { ApiError } from "@shared/api";
import type { MemoryImportResponse } from "@shared/api/generated";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithQueryClient } from "@/__tests__/helpers/queryClient";
import MemoryManagement from "@/features/memory/components/MemoryManagement";
import { MEMORY_EXPORT_PROMPT } from "@/features/memory/constants";
import { useMemoryImport } from "@/features/memory/stores/memoryImportStore";
import { api } from "@/lib/api/typed";
import { toast } from "@/lib/toast";

const TOAST_ID = "memory-import";

vi.mock("@/lib/toast", () => ({
  toast: {
    error: vi.fn(),
    success: vi.fn(),
    info: vi.fn(),
    loading: vi.fn((_title: string, options: { id: string }) => options.id),
  },
}));

vi.mock("@/lib/api/typed", () => ({
  api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
}));

const IMPORT_ID = "0b6f3f0e-6a0a-4a58-9a52-0d1f6f7a7b11";
const LIST = "- You live in Lisbon";

let progress: Partial<MemoryImportResponse>;

/** The page's reads: an empty memory, and the import wherever the test left it. */
function answer(path: string) {
  if (path === "/api/v1/memory/import/{import_id}") {
    return { import_id: IMPORT_ID, added: 0, updated: 0, ...progress };
  }
  return path === "/api/v1/memory/tree" ? { tree: [], total_count: 0 } : {};
}

const treeReads = () =>
  vi.mocked(api.get).mock.calls.filter(([p]) => p === "/api/v1/memory/tree")
    .length;

const pastedList = () =>
  screen.findByLabelText<HTMLTextAreaElement>("Your assistant's answer");

async function importList() {
  fireEvent.click(screen.getByRole("button", { name: "Import memories" }));
  fireEvent.change(await pastedList(), {
    target: { value: LIST },
  });
  fireEvent.click(screen.getByRole("button", { name: "Import" }));
}

describe("importing memories", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useMemoryImport.setState({
      isImporting: false,
      importsDone: 0,
      importsEnded: 0,
    });
    progress = { status: "running" };
    vi.mocked(api.get).mockImplementation(async (path) => answer(path));
    vi.mocked(api.post).mockResolvedValue({
      import_id: IMPORT_ID,
      status: "running",
    });
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });

  afterEach(() => vi.useRealTimers());

  it("opens ChatGPT and Claude with the prompt typed in", async () => {
    renderWithQueryClient(<MemoryManagement />);
    fireEvent.click(screen.getByRole("button", { name: "Import memories" }));

    for (const [name, host] of [
      ["Ask ChatGPT", "chatgpt.com"],
      ["Ask Claude", "claude.ai"],
    ]) {
      const link = await screen.findByRole<HTMLAnchorElement>("link", { name });
      const url = new URL(link.href);
      expect(url.host).toBe(host);
      expect(url.searchParams.get("q")).toBe(MEMORY_EXPORT_PROMPT);
    }
  });

  it("gets out of the way at once, and says what was added when it is done", async () => {
    renderWithQueryClient(<MemoryManagement />);
    await importList();

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(toast.loading).toHaveBeenCalledWith("Importing your memories…", {
      id: TOAST_ID,
    });
    expect(api.post).toHaveBeenCalledWith("/api/v1/memory/import", {
      body: { source: "other", content: LIST },
      silent: true,
    });
    await act(() => vi.advanceTimersByTimeAsync(3_000));
    expect(toast.success).not.toHaveBeenCalled();
    const before = treeReads();

    progress = { status: "done", added: 12, updated: 1 };
    await act(() => vi.advanceTimersByTimeAsync(3_000));

    expect(vi.mocked(toast.success).mock.calls).toEqual([
      ["12 memories added, 1 updated", { id: TOAST_ID }],
    ]);
    expect(treeReads()).toBe(before + 1);
    fireEvent.click(screen.getByRole("button", { name: "Import memories" }));
    expect((await pastedList()).value).toBe("");
  });

  it("is still followed after leaving the page", async () => {
    const { unmount } = renderWithQueryClient(<MemoryManagement />);
    await importList();
    unmount();

    progress = { status: "done", added: 1, updated: 0 };
    await act(() => vi.advanceTimersByTimeAsync(3_000));

    expect(toast.success).toHaveBeenCalledWith("1 memory added", {
      id: TOAST_ID,
    });
  });

  it("keeps the list when the import fails, and tries it again from the toast", async () => {
    renderWithQueryClient(<MemoryManagement />);
    await importList();
    const before = treeReads();

    progress = { status: "failed" };
    await act(() => vi.advanceTimersByTimeAsync(3_000));

    expect(toast.error).toHaveBeenCalledTimes(1);
    // It may have saved some before it failed.
    expect(treeReads()).toBe(before + 1);
    fireEvent.click(screen.getByRole("button", { name: "Import memories" }));
    expect((await pastedList()).value).toBe(LIST);
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: "Import" })
        .disabled,
    ).toBe(false);

    const [title, options] = vi.mocked(toast.error).mock.calls[0];
    expect(title).toBe("Couldn't import your memories");
    progress = { status: "done", added: 2, updated: 0 };
    options?.action?.onClick();
    await act(() => vi.advanceTimersByTimeAsync(3_000));

    expect(vi.mocked(api.post).mock.calls[1]).toEqual(
      vi.mocked(api.post).mock.calls[0],
    );
    expect(toast.success).toHaveBeenCalledWith("2 memories added", {
      id: TOAST_ID,
    });
  });

  it("asks again after a blip, and stops when the plan has ended", async () => {
    renderWithQueryClient(<MemoryManagement />);
    await importList();
    const failWith = (error: Error) =>
      vi.mocked(api.get).mockImplementation(async (path) => {
        if (path !== "/api/v1/memory/import/{import_id}") return answer(path);
        throw error;
      });

    failWith(new Error("Network Error"));
    await act(() => vi.advanceTimersByTimeAsync(3_000));
    expect(toast.error).not.toHaveBeenCalled();

    failWith(
      ApiError.fromBody(402, {
        code: "subscription_required",
        message: "Subscribe to keep going.",
      }),
    );
    await act(() => vi.advanceTimersByTimeAsync(3_000));

    expect(toast.error).toHaveBeenCalledWith(
      "Couldn't import your memories",
      expect.objectContaining({
        id: TOAST_ID,
        description: "Subscribe to keep going.",
      }),
    );
  });
});
