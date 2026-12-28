// @vitest-environment jsdom
import { ApiError } from "@shared/api";
import type { MemoryImportResponse } from "@shared/api/generated";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithQueryClient } from "@/__tests__/helpers/queryClient";
import MemoryManagement from "@/features/memory/components/MemoryManagement";
import { MEMORY_EXPORT_PROMPT } from "@/features/memory/constants";
import { api } from "@/lib/api/typed";
import { toast } from "@/lib/toast";

vi.mock("@/lib/toast", () => ({
  toast: { error: vi.fn(), success: vi.fn(), info: vi.fn() },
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

async function importList() {
  fireEvent.click(screen.getByRole("button", { name: "Import memories" }));
  fireEvent.change(await screen.findByLabelText("Your assistant's answer"), {
    target: { value: LIST },
  });
  fireEvent.click(screen.getByRole("button", { name: "Import" }));
}

describe("importing memories", () => {
  beforeEach(() => {
    vi.clearAllMocks();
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

  it("imports the pasted list, says what was added and shows the memories again", async () => {
    renderWithQueryClient(<MemoryManagement />);
    await importList();
    expect(await screen.findByRole("status")).toBeTruthy();
    expect(api.post).toHaveBeenCalledWith("/api/v1/memory/import", {
      body: { source: "other", content: LIST },
      silent: true,
    });
    const before = treeReads();

    progress = { status: "done", added: 12, updated: 1 };
    await act(() => vi.advanceTimersByTimeAsync(3_000));

    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        "12 memories added, 1 updated",
      ),
    );
    expect(toast.success).toHaveBeenCalledTimes(1);
    expect(treeReads()).toBeGreaterThan(before);
  });

  it("keeps the pasted list when the import fails, so it can be tried again", async () => {
    renderWithQueryClient(<MemoryManagement />);
    await importList();
    const before = treeReads();

    progress = { status: "failed" };
    await act(() => vi.advanceTimersByTimeAsync(3_000));

    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    // The parts it had read are saved, so the page shows them.
    expect(treeReads()).toBeGreaterThan(before);
    const box = screen.getByLabelText<HTMLTextAreaElement>(
      "Your assistant's answer",
    );
    expect(box.value).toBe(LIST);
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: "Import" })
        .disabled,
    ).toBe(false);
  });

  it("stops waiting when the plan has ended, instead of asking forever", async () => {
    renderWithQueryClient(<MemoryManagement />);
    await importList();

    vi.mocked(api.get).mockImplementation(async (path) => {
      if (path !== "/api/v1/memory/import/{import_id}") return answer(path);
      throw ApiError.fromBody(402, {
        code: "subscription_required",
        message: "Subscribe to keep going.",
      });
    });
    await act(() => vi.advanceTimersByTimeAsync(3_000));

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(
        "Couldn't import your memories",
        { description: "Subscribe to keep going." },
      ),
    );
    expect(screen.queryByRole("status")).toBeNull();
  });
});
