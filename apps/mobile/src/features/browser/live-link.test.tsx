import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import LiveLinkScreen from "@/app/live/[code]";
import { ApiError } from "@/lib/api";
import { useSessionStore } from "@/lib/session";

const { signInToSite, get, post } = vi.hoisted(() => ({
  signInToSite: vi.fn(),
  get: vi.fn(),
  post: vi.fn(),
}));
vi.mock("../../../modules/site-sign-in", () => ({
  canSignInToSites: true,
  signInToSite,
}));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  api: { get, post },
}));
vi.mock("expo-router", () => ({
  Redirect: ({ href }: { href: { params: { url: string } } }) =>
    `goes to ${href.params.url}`,
  useLocalSearchParams: () => ({ code: "abc123" }),
  useRouter: () => ({ replace: vi.fn() }),
}));

const PAGE = {
  handoff_id: "h1",
  url: "https://shop.com/login",
  sites: ["shop.com"],
};
const LOGIN = { url: "https://shop.com/", cookies: [], origins: [] };
const LIVE_PAGE = "goes to https://heygaia.io/live/abc123";

const open = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <LiveLinkScreen />
    </QueryClientProvider>,
  );

describe("a texted link opened in the app", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    get.mockResolvedValue(PAGE);
    useSessionStore.getState().setSession({
      origin: "https://api.test",
      token: "gmd_ada",
      user: { id: "ada", email: "ada@example.test", name: "Ada" },
    });
  });

  it("opens the real site at once and hands the login over as the signed-in user", async () => {
    signInToSite.mockResolvedValue(LOGIN);
    post.mockResolvedValue({ status: "completed" });
    open();

    await screen.findByText("You're signed in");
    expect(get).toHaveBeenCalledWith("/browser/live/abc123/sign-in");
    expect(signInToSite.mock.calls).toEqual([[PAGE.url, PAGE.sites]]);
    // By the hand-off, which the server gives only to its owner, never by the link's code.
    expect(post.mock.calls).toEqual([["/browser/handoffs/h1/login", LOGIN]]);
  });

  it("can be opened again after the site was closed without signing in", async () => {
    signInToSite.mockResolvedValue(null);
    open();

    fireEvent.click(await screen.findByText("Open the site again"));

    await waitFor(() => expect(signInToSite).toHaveBeenCalledTimes(2));
    expect(post).not.toHaveBeenCalled();
  });

  it("says why GAIA could not use the login", async () => {
    signInToSite.mockResolvedValue(LOGIN);
    post.mockRejectedValue(new ApiError("Not your link", 403));
    open();

    await screen.findByText("Not your link");
    expect(screen.getByText("Try again")).toBeTruthy();
  });

  it("shows the live browser for a step that is not a sign-in", async () => {
    get.mockRejectedValue(new ApiError("Not waiting", 404));
    open();

    await screen.findByText(LIVE_PAGE);
    expect(signInToSite).not.toHaveBeenCalled();
  });

  it("shows the live browser to someone signed out of GAIA", () => {
    useSessionStore.getState().setSignedOut();
    open();

    expect(screen.getByText(LIVE_PAGE)).toBeTruthy();
    expect(get).not.toHaveBeenCalled();
  });
});
