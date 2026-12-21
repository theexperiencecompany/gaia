// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { LiveViewPage } from "@/features/chat/components/browser/LiveViewPage";

const { postLiveDecision, live } = vi.hoisted(() => ({
  postLiveDecision: vi.fn(),
  live: {
    status: "live" as "live" | "closed",
    page: { url: "https://shop.test/pay", title: "Pay", favicon: null },
  },
}));

vi.mock("next/image", () => ({ default: () => null }));
vi.mock("@/hooks/ui/useMobile", () => ({ useIsMobile: () => false }));
vi.mock("@/features/browser/api/browserApi", () => ({
  browserApi: { postLiveDecision },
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
