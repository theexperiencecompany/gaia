// @vitest-environment jsdom

import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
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
  default: () => null,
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

describe("a browser waiting on the user, picked up by a later run", () => {
  it("shows the older card the newest status and drops its stale prompt", () => {
    render(
      <>
        <BrowserTaskSection data={waitingRun} />
        <BrowserTaskSection data={laterRun} />
      </>,
    );

    expect(screen.queryByText("Action needed")).toBeNull();
    expect(screen.queryByText("handoff-prompt")).toBeNull();
    expect(screen.getAllByText("Working")).toHaveLength(2);
  });

  it("keeps a lone waiting card waiting", () => {
    render(<BrowserTaskSection data={waitingRun} />);

    expect(screen.getByText("Action needed")).toBeTruthy();
    expect(screen.getByText("handoff-prompt")).toBeTruthy();
  });
});
