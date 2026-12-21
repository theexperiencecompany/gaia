// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { HandoffPrompt } from "@/features/chat/components/bubbles/bot/HandoffPrompt";
import type { BrowserHandoffSnapshot } from "@/types/features/browserTaskTypes";

const { useLiveView } = vi.hoisted(() => ({
  useLiveView: vi.fn((sessionId: string | null | undefined) => ({
    socketUrl: sessionId ? "wss://browser.test/live" : null,
    pageUrl: sessionId ? "https://gaia.test/live/s1" : null,
    renew: vi.fn(),
  })),
}));

vi.mock("@/features/browser/hooks/useLiveView", () => ({ useLiveView }));
vi.mock("@/features/browser/hooks/useLiveBrowser", () => ({
  useLiveBrowser: vi.fn(() => ({ status: "connecting" })),
}));
vi.mock("@/features/chat/components/bubbles/bot/LiveScreen", () => ({
  LiveScreen: () => <div data-testid="live-screen" />,
}));
vi.mock("@/hooks/ui/useMobile", () => ({ useIsMobile: () => false }));

const ASK: BrowserHandoffSnapshot = {
  kind: "handoff",
  handoff_id: "h1",
  category: "none",
  mode: "reply",
  reason: "What phone number should I put on the form?",
  session_id: "s1",
  status: "pending",
};

describe("a browser handoff on the web", () => {
  beforeEach(() => {
    useLiveView.mockClear();
  });

  it("asks a question to reply to in chat with no live browser and no take-over", () => {
    render(
      <HandoffPrompt
        handoff={ASK}
        surface={{ kind: "card", openPanel: vi.fn() }}
      />,
    );

    expect(screen.getByText("Reply in chat to continue")).toBeTruthy();
    expect(screen.queryByTestId("live-screen")).toBeNull();
    expect(screen.queryByText("Take over")).toBeNull();
    // Only a reply answers a question: "I'm done" would resume the run with no answer.
    expect(screen.queryByText("I’m done")).toBeNull();
    expect(screen.getByText("Stop task")).toBeTruthy();
    expect(useLiveView).toHaveBeenCalledWith(null);
  });

  it("hands a step on the page over with the live browser and a take-over", () => {
    render(
      <HandoffPrompt
        handoff={{ ...ASK, category: "credentials", mode: "take_over" }}
        surface={{ kind: "card", openPanel: vi.fn() }}
      />,
    );

    expect(screen.getByText("Sign in to continue")).toBeTruthy();
    expect(screen.getByTestId("live-screen")).toBeTruthy();
    expect(screen.getByText("Take over")).toBeTruthy();
    expect(screen.getByText("I’m done")).toBeTruthy();
  });
});
