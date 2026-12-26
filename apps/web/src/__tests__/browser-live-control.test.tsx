// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LiveControl } from "@/features/browser/components/LiveControl";
import { BrowserLivePanel } from "@/features/chat/components/browser/BrowserLivePanel";
import type { BrowserHandoffSnapshot } from "@/types/features/browserTaskTypes";

const { stop, liveView } = vi.hoisted(() => ({
  stop: vi.fn(),
  liveView: { socketUrl: "wss://browser.test/live" as string | null },
}));

vi.mock("@/features/chat/hooks/useStopStream", () => ({
  useStopStream: () => stop,
}));
vi.mock("@/features/browser/hooks/useLiveView", () => ({
  useLiveView: () => ({
    socketUrl: liveView.socketUrl,
    pageUrl: "https://gaia.test/live/s1",
    renew: vi.fn(),
  }),
}));
vi.mock("@/features/browser/hooks/useLiveBrowser", () => ({
  useLiveBrowser: () => ({
    status: "live",
    fitTo: () => undefined,
    page: { url: "https://aws.amazon.com/support", title: null, favicon: null },
  }),
}));
vi.mock("@/features/chat/components/bubbles/bot/LiveScreen", () => ({
  LiveScreen: () => <div data-testid="live-screen" />,
}));

const SIGN_IN: BrowserHandoffSnapshot = {
  kind: "handoff",
  handoff_id: "h1",
  category: "credentials",
  mode: "take_over",
  reason: "Sign in to AWS so I can send your case reply",
  session_id: "s1",
  status: "pending",
};

function renderPanel(pendingHandoff: BrowserHandoffSnapshot | null) {
  return render(
    <BrowserLivePanel
      sessionId="s1"
      phase={{
        status: pendingHandoff ? "awaiting_user" : "running",
        ended: false,
        working: !pendingHandoff,
      }}
      currentTask="Opened your AWS support case"
      pendingHandoff={pendingHandoff}
      onClose={vi.fn()}
    />,
  );
}

describe("who is in control of the live browser", () => {
  afterEach(() => {
    liveView.socketUrl = "wss://browser.test/live";
  });

  it("glows and says GAIA is in control while it drives, with a Stop", () => {
    renderPanel(null);

    expect(screen.getByTestId("live-driving-glow")).toBeTruthy();
    expect(screen.getByText("GAIA is in control")).toBeTruthy();
    expect(screen.getByText("Opened your AWS support case")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(stop).toHaveBeenCalledTimes(1);
  });

  it("drops the glow on the user's turn and offers the step's own actions", () => {
    renderPanel(SIGN_IN);

    expect(screen.queryByTestId("live-driving-glow")).toBeNull();
    expect(screen.queryByText("GAIA is in control")).toBeNull();
    expect(screen.getByText("Your turn")).toBeTruthy();
    expect(screen.getByText(SIGN_IN.reason)).toBeTruthy();
    expect(screen.getByText("I’m done")).toBeTruthy();
    expect(screen.getByText("Stop task")).toBeTruthy();
  });

  it("still offers the user's turn actions while no live socket exists yet", () => {
    liveView.socketUrl = null;

    renderPanel(SIGN_IN);

    expect(screen.getByText("Connecting…")).toBeTruthy();
    expect(screen.getByText("I’m done")).toBeTruthy();
    expect(screen.getByText("Stop task")).toBeTruthy();
  });
});

describe("where the control bar sits", () => {
  const YOUR_TURN = {
    kind: "waiting",
    title: "Sign in",
    actions: <span>actions</span>,
  } as const;

  it("sits outside the page when docked, so it can hide no field", () => {
    render(
      <LiveControl control={YOUR_TURN} docked>
        <div data-testid="page" />
      </LiveControl>,
    );

    const area = screen.getByTestId("page").parentElement;
    expect(area?.contains(screen.getByRole("status"))).toBe(false);
  });

  it("floats over the page on a desktop", () => {
    render(
      <LiveControl control={YOUR_TURN}>
        <div data-testid="page" />
      </LiveControl>,
    );

    const area = screen.getByTestId("page").parentElement;
    expect(area?.contains(screen.getByRole("status"))).toBe(true);
  });
});
