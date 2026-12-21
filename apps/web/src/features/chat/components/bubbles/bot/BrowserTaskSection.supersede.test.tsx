// @vitest-environment jsdom

import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { useBrowserPanel } from "@/features/browser/stores/browserPanelStore";
import BrowserTaskSection from "@/features/chat/components/bubbles/bot/BrowserTaskSection";
import type { BrowserTaskSnapshot } from "@/types/features/browserTaskTypes";

vi.mock("@/features/browser/hooks/useLiveView", () => ({
  useLiveView: () => ({ socketUrl: null, pageUrl: null, renew: vi.fn() }),
}));
vi.mock("@/hooks/ui/useMobile", () => ({ useIsMobile: () => true }));
vi.mock("@/stores/layoutStore", () => ({
  useLayoutSidebar: () => ({ setOpen: vi.fn() }),
}));
vi.mock("@/components/layout/sidebar/RightSidebarPanel", () => ({
  default: () => <div>side-panel</div>,
}));
vi.mock("../../browser/BrowserLivePanel", () => ({
  BrowserLivePanel: () => null,
}));
vi.mock("./HandoffPrompt", () => ({
  HandoffPrompt: () => <div>handoff-prompt</div>,
}));
vi.mock("./LivePreview", () => ({ LivePreview: () => null }));
vi.mock("./RecapViewer", () => ({ RecapViewer: () => null }));

const SESSION_ID = "sess-1";

const waitingRun = [
  {
    kind: "session",
    session_id: SESSION_ID,
    status: "awaiting_user",
    task: "Sign in",
  },
  {
    kind: "handoff",
    handoff_id: "h1",
    status: "pending",
    mode: "take_over",
  },
] as BrowserTaskSnapshot[];

const laterRun = [
  {
    kind: "session",
    session_id: SESSION_ID,
    status: "running",
    task: "Sign in",
  },
] as BrowserTaskSnapshot[];

const EARLIER = "2026-12-05T10:00:00Z";
const LATER = "2026-12-05T10:05:00Z";

describe("a browser waiting on the user, picked up by a later run", () => {
  it("shows the older card the newest status and drops its stale prompt", () => {
    render(
      <>
        <BrowserTaskSection data={waitingRun} emittedAt={EARLIER} />
        <BrowserTaskSection data={laterRun} emittedAt={LATER} />
      </>,
    );

    expect(screen.queryByText("Action needed")).toBeNull();
    expect(screen.queryByText("handoff-prompt")).toBeNull();
    expect(screen.getAllByText("Working")).toHaveLength(2);
  });

  it("decides by emission time, not mount order, when the older card mounts last", () => {
    render(
      <>
        <BrowserTaskSection data={laterRun} emittedAt={LATER} />
        <BrowserTaskSection data={waitingRun} emittedAt={EARLIER} />
      </>,
    );

    expect(screen.queryByText("Action needed")).toBeNull();
    expect(screen.queryByText("handoff-prompt")).toBeNull();
    expect(screen.getAllByText("Working")).toHaveLength(2);
  });

  it("leaves the side panel to the later run, so the older card streams nothing", () => {
    useBrowserPanel.getState().open(SESSION_ID);
    render(
      <>
        <BrowserTaskSection data={waitingRun} emittedAt={EARLIER} />
        <BrowserTaskSection data={laterRun} emittedAt={LATER} />
      </>,
    );

    expect(screen.getAllByText("side-panel")).toHaveLength(1);
    useBrowserPanel.getState().close();
  });

  it("hands the side panel to a later run whose card began on the session this one fell back to", () => {
    const fellBack = [
      {
        kind: "session",
        session_id: "sess-0",
        status: "running",
        task: "Sign in",
      },
      ...waitingRun,
    ] as BrowserTaskSnapshot[];
    useBrowserPanel.getState().open("sess-0");
    render(
      <>
        <BrowserTaskSection data={fellBack} emittedAt={EARLIER} />
        <BrowserTaskSection data={laterRun} emittedAt={LATER} />
      </>,
    );

    expect(useBrowserPanel.getState().cardId).toBe(SESSION_ID);
    expect(screen.getAllByText("side-panel")).toHaveLength(1);
    useBrowserPanel.getState().close();
  });

  it("keeps a lone waiting card waiting", () => {
    render(<BrowserTaskSection data={waitingRun} emittedAt={EARLIER} />);

    expect(screen.getByText("Action needed")).toBeTruthy();
    expect(screen.getByText("handoff-prompt")).toBeTruthy();
  });
});
