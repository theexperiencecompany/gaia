// @vitest-environment jsdom
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { LiveStatus } from "@/features/browser/hooks/useLiveBrowser";
import { LiveViewPage } from "@/features/chat/components/browser/LiveViewPage";

const { postLiveDecision, reopenLapsedLink, live } = vi.hoisted(() => ({
  postLiveDecision: vi.fn(),
  reopenLapsedLink: vi.fn(),
  live: {
    status: "live" as LiveStatus,
    shown: true,
    onPhone: false,
    redial: vi.fn(),
    page: { url: "https://shop.test/pay", title: "Pay", favicon: null },
  },
}));

vi.mock("next/image", () => ({ default: () => null }));
vi.mock("@/hooks/ui/useMediaQuery", () => ({ default: () => live.onPhone }));
vi.mock("@/features/mascot/components/Mascot", () => ({
  Mascot: () => <div data-testid="mascot" />,
}));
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
vi.mock("@/features/chat/components/bubbles/bot/LiveTools", () => ({
  LiveTools: () => null,
}));

const OPENING = "Opening the browser…";
const page = () => <LiveViewPage code="abc" token={null} chat={null} />;

describe("the full-page live view", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    live.status = "live";
    live.shown = true;
    live.onPhone = false;
  });

  it.each([
    ["telegram", true, 1],
    ["telegram", false, 0],
    ["not-an-app", true, 0],
  ])("leads back to the chat app %s on a phone (%s)", (chat, onPhone, ways) => {
    live.status = "closed";
    live.onPhone = onPhone;
    render(<LiveViewPage code="abc" token={null} chat={chat} />);
    expect(screen.queryAllByRole("button", { name: /Back to/ })).toHaveLength(
      ways,
    );
  });

  it("covers itself until there is a page to look at", () => {
    live.status = "connecting";
    live.shown = false;
    const { rerender } = render(page());
    expect(screen.getByText(OPENING)).toBeTruthy();
    expect(screen.getByText("Stop task").closest("[inert]")).toBeTruthy();

    // Connected, but nothing drawn yet: still nothing to look at.
    live.status = "live";
    rerender(page());
    expect(screen.getByText(OPENING)).toBeTruthy();

    live.shown = true;
    rerender(page());
    expect(screen.getByText("Stop task").closest("[inert]")).toBeNull();
  });

  // Regression: the fade waited on the motion bundle, so a page live before it loaded stayed covered.
  it("lifts the cover without waiting for any animation to load", () => {
    live.shown = false;
    const { rerender } = render(page());
    const cover = () => screen.queryByText(OPENING)?.closest("[aria-hidden]");
    expect(cover()?.getAttribute("aria-hidden")).toBe("false");

    live.shown = true;
    rerender(page());

    expect(cover()?.getAttribute("aria-hidden")).toBe("true");
    expect(cover()?.className).toContain("invisible");
  });

  it.each([
    ["I’m done", "completed", "All done here"],
    ["Stop task", "cancelled", "Task stopped"],
  ])(
    "ends on one clear answer after %s, whatever the stream does",
    async (button, status, title) => {
      let answer: (value: { status: string }) => void = () => undefined;
      postLiveDecision.mockReturnValue(
        new Promise((resolve) => {
          answer = resolve;
        }),
      );
      const { rerender } = render(page());

      fireEvent.click(screen.getByText(button));
      // The link ends as the decision lands, sometimes ahead of its answer.
      live.status = "closed";
      rerender(page());
      expect(screen.queryByText("This link has ended")).toBeNull();
      await act(async () => answer({ status }));

      expect(screen.getByText(title)).toBeTruthy();
      expect(screen.getByText(/go back to your chat/i)).toBeTruthy();
      for (const stale of [
        "Your turn",
        "Live, you're in control",
        "Stop task",
      ]) {
        expect(screen.queryByText(stale)).toBeNull();
      }
    },
  );

  it("gives the choice back when the answer could not be sent", async () => {
    postLiveDecision.mockRejectedValue(new Error("offline"));
    render(page());

    await act(async () => fireEvent.click(screen.getByText("I’m done")));

    expect(screen.getByText("I’m done")).toBeTruthy();
  });

  it("says a spent link has ended and where to go, offering nothing to press", () => {
    live.status = "closed";
    live.shown = false;
    render(page());

    expect(screen.getByText("This link has ended")).toBeTruthy();
    expect(screen.getByText(/go back to your chat/i)).toBeTruthy();
    expect(screen.queryByText("Stop task")).toBeNull();
    expect(screen.queryByText("I’m done")).toBeNull();
  });

  it("offers to try again when the connection is lost, rather than calling the link ended", () => {
    live.status = "lost";
    render(page());

    expect(screen.queryByText("This link has ended")).toBeNull();
    fireEvent.click(screen.getByText("Try again"));

    expect(live.redial).toHaveBeenCalledOnce();
  });

  it("sends a web card's link that no longer opens back to the chat, which has a new one", () => {
    live.status = "lost";
    render(<LiveViewPage code="s1" token="lapsed" chat={null} />);

    expect(screen.getByText("This link has ended")).toBeTruthy();
    expect(screen.queryByText("Try again")).toBeNull();
  });

  it("keeps the last picture in view while it reconnects", () => {
    live.status = "connecting";
    render(page());

    expect(screen.getByText("Reconnecting…")).toBeTruthy();
    expect(
      screen.getByText(OPENING).closest('[aria-hidden="true"]'),
    ).toBeTruthy();
  });
});

describe("a link opened after it lapsed", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    live.status = "lapsed";
  });

  it("offers the browser back instead of saying the session ended", async () => {
    reopenLapsedLink.mockResolvedValue(undefined);
    render(<LiveViewPage code="abc" token={null} chat={null} />);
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
    render(<LiveViewPage code="abc" token={null} chat={null} />);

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
