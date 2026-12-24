// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { LiveViewPage } from "@/features/chat/components/browser/LiveViewPage";

const { postLiveDecision, reopenLapsedLink, live } = vi.hoisted(() => ({
  postLiveDecision: vi.fn(),
  reopenLapsedLink: vi.fn(),
  live: {
    status: "live" as "live" | "closed" | "lapsed",
    page: { url: "https://shop.test/pay", title: "Pay", favicon: null },
  },
}));

vi.mock("next/image", () => ({ default: () => null }));
vi.mock("@/hooks/ui/useMediaQuery", () => ({ default: () => false }));
vi.mock("@/features/browser/api/browserApi", () => ({
  browserApi: { postLiveDecision, reopenLapsedLink },
  liveSocketUrl: () => "wss://browser.test/live",
}));
vi.mock("@/features/browser/hooks/useLiveBrowser", () => ({
  useLiveBrowser: () => live,
}));
vi.mock("@/features/chat/components/bubbles/bot/LiveScreen", () => ({
  LiveScreen: () => <div data-testid="live-screen" />,
}));
vi.mock("@/features/chat/components/bubbles/bot/LiveKeyboard", () => ({
  LiveKeyboard: () => null,
}));

describe("the full-page live view's decision", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    live.status = "live";
  });

  it("keeps the answer to a decision after the stream closes", async () => {
    postLiveDecision.mockResolvedValue({ status: "completed" });
    const { rerender } = render(<LiveViewPage code="abc" token={null} />);

    fireEvent.click(screen.getByText("I’m done"));
    live.status = "closed";
    rerender(<LiveViewPage code="abc" token={null} />);

    await waitFor(() =>
      expect(screen.getByText("Done, resuming the task.")).toBeTruthy(),
    );
    expect(screen.queryByText("Stop task")).toBeNull();
  });

  it("withdraws an undecided ask when the stream closes", () => {
    const { rerender } = render(<LiveViewPage code="abc" token={null} />);
    expect(screen.getByText("Stop task")).toBeTruthy();

    live.status = "closed";
    rerender(<LiveViewPage code="abc" token={null} />);

    expect(screen.queryByText("Stop task")).toBeNull();
    expect(screen.queryByText("I’m done")).toBeNull();
  });
});

describe("a link opened after it lapsed", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    live.status = "lapsed";
  });

  it("offers the browser back instead of saying the session ended", async () => {
    reopenLapsedLink.mockResolvedValue(undefined);
    render(<LiveViewPage code="abc" token={null} />);
    expect(screen.queryByText("Session ended")).toBeNull();
    expect(screen.queryByTestId("live-screen")).toBeNull();
    expect(screen.queryByText("I’m done")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Reopen browser" }));

    await waitFor(() =>
      expect(screen.getByText("Check your chat")).toBeTruthy(),
    );
    expect(reopenLapsedLink).toHaveBeenCalledExactlyOnceWith("abc");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("offers it again when asking failed", async () => {
    reopenLapsedLink.mockRejectedValueOnce(new Error("410"));
    render(<LiveViewPage code="abc" token={null} />);

    fireEvent.click(screen.getByRole("button", { name: "Reopen browser" }));

    await waitFor(() => expect(reopenLapsedLink).toHaveBeenCalledOnce());
    await waitFor(() =>
      expect(
        screen
          .getByRole("button", { name: "Reopen browser" })
          .hasAttribute("disabled"),
      ).toBe(false),
    );
    expect(screen.queryByText("Check your chat")).toBeNull();
  });
});
