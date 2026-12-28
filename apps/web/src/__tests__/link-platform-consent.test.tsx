// @vitest-environment jsdom
/**
 * A link token names the chat account that asked for it, and the link can come
 * from anyone. The page shows both accounts before Connect does anything.
 */

import { ApiError } from "@shared/api";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import LinkPlatformClient from "@/app/[locale]/(main)/auth/link-platform/client";
import {
  CURRENT_USER_QUERY_KEY,
  currentUserQueryOptions,
  patchCurrentUser,
} from "@/features/auth/hooks/useCurrentUser";

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  fetchUserInfo: vi.fn(),
  user: undefined as { email: string } | undefined,
  userUpdatedAt: 0,
}));

vi.mock("canvas-confetti", () => ({ default: vi.fn() }));

vi.mock("@/lib/api/typed", () => ({
  api: { get: mocks.get, post: mocks.post },
}));

vi.mock("@/lib/toast", () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}));

vi.mock("@/features/auth/hooks/useAuth", () => ({
  useAuth: () => ({ isAuthenticated: true }),
}));

vi.mock("@/features/auth/api/authApi", () => ({
  authApi: { fetchUserInfo: mocks.fetchUserInfo },
}));

/** A page whose /me answered `userUpdatedAt`; without a user it is still waiting. */
const pageClient = () => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  if (mocks.user) {
    client.setQueryData(CURRENT_USER_QUERY_KEY, mocks.user, {
      updatedAt: mocks.userUpdatedAt,
    });
  }
  return client;
};

const renderPage = (client = pageClient()) =>
  render(
    <QueryClientProvider client={client}>
      <LinkPlatformClient platform="telegram" token="tok_1" />
    </QueryClientProvider>,
  );

const connectButton = () =>
  screen.getByRole<HTMLButtonElement>("button", { name: "Connect Telegram" });

beforeEach(() => {
  vi.clearAllMocks();
  mocks.fetchUserInfo.mockReturnValue(new Promise(() => undefined));
  window.matchMedia = vi.fn().mockReturnValue({ matches: true });
  mocks.user = { email: "alex@example.com" };
  mocks.userUpdatedAt = Date.now();
  mocks.get.mockResolvedValue({
    platform: "telegram",
    username: "sam_t",
    display_name: "Sam",
  });
  mocks.post.mockResolvedValue({});
});

describe("link-platform consent", () => {
  it("shows both accounts and a warning", async () => {
    renderPage();

    expect(await screen.findByText("@sam_t (Sam)")).toBeTruthy();
    expect(screen.getByText("Telegram account")).toBeTruthy();
    expect(screen.getByText("GAIA account")).toBeTruthy();
    expect(screen.getByText("alex@example.com")).toBeTruthy();
    expect(
      screen.getByText(/Only connect a Telegram account that is yours/),
    ).toBeTruthy();
  });

  it.each([
    [{ username: "sam_t", display_name: null }, "@sam_t"],
    [{ username: null, display_name: "Sam" }, "Sam"],
    [{ username: null, display_name: null }, "Name not given"],
  ])("names the chat account from %o", async (names, shown) => {
    mocks.get.mockResolvedValue({ platform: "telegram", ...names });
    renderPage();

    expect(await screen.findByText(shown)).toBeTruthy();
  });

  it("cuts a long chat name", async () => {
    mocks.get.mockResolvedValue({
      platform: "telegram",
      username: null,
      display_name: "x".repeat(200),
    });
    renderPage();

    expect(await screen.findByText(`${"x".repeat(64)}…`)).toBeTruthy();
  });

  it("keeps Connect off until both accounts are on screen", async () => {
    let answer: (info: object) => void = () => undefined;
    mocks.get.mockReturnValue(
      new Promise((resolve) => {
        answer = resolve;
      }),
    );
    renderPage();

    expect(connectButton().disabled).toBe(true);
    answer({ platform: "telegram", username: "sam_t", display_name: null });
    await screen.findByText("@sam_t");
    expect(connectButton().disabled).toBe(false);

    fireEvent.click(connectButton());
    expect(await screen.findByText("You're connected!")).toBeTruthy();
    expect(mocks.post).toHaveBeenCalledWith(
      "/api/v1/platform-links/{platform}",
      {
        path: { platform: "telegram" },
        body: { token: "tok_1" },
        silent: true,
      },
    );
  });

  it("keeps Connect off while the GAIA account is unknown", async () => {
    mocks.user = undefined;
    renderPage();

    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(1));
    await Promise.resolve();
    expect(connectButton().disabled).toBe(true);
    expect(screen.queryByText("@sam_t (Sam)")).toBeNull();
  });

  it("neither shows nor uses an account remembered from an earlier visit", async () => {
    mocks.userUpdatedAt = 1;
    renderPage();

    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(1));
    await Promise.resolve();
    expect(screen.queryByText("alex@example.com")).toBeNull();
    expect(connectButton().disabled).toBe(true);
  });

  it("still waits for /me when another change patches the remembered account", async () => {
    mocks.userUpdatedAt = 1;
    let answerMe: (user: { email: string }) => void = () => undefined;
    mocks.fetchUserInfo.mockReturnValue(
      new Promise((resolve) => {
        answerMe = resolve;
      }),
    );
    const client = pageClient();
    renderPage(client);
    const me = client.fetchQuery({ ...currentUserQueryOptions, staleTime: 0 });
    await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(mocks.fetchUserInfo).toHaveBeenCalledTimes(1));

    await act(async () => {
      patchCurrentUser(client, { name: "Alex" });
      // The query cache tells its readers in a later task.
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(client.getQueryData(CURRENT_USER_QUERY_KEY)).toMatchObject({
      name: "Alex",
    });
    expect(screen.queryByText("alex@example.com")).toBeNull();
    expect(connectButton().disabled).toBe(true);

    await act(async () => {
      answerMe({ email: "sam@example.com" });
      await me;
    });
    expect(await screen.findByText("sam@example.com")).toBeTruthy();
    expect(screen.queryByText("alex@example.com")).toBeNull();
    expect(connectButton().disabled).toBe(false);
  });

  it("shows a long account email whole", async () => {
    const email = `${"x".repeat(80)}@example.com`;
    mocks.user = { email };
    renderPage();

    expect(await screen.findByText(email)).toBeTruthy();
  });

  it("turns Connect off again when a later lookup fails", async () => {
    const client = pageClient();
    renderPage(client);
    await screen.findByText("@sam_t (Sam)");

    mocks.get.mockRejectedValue(ApiError.fromBody(503, {}));
    await client.refetchQueries({ queryKey: ["link-token-info"] });

    expect(
      await screen.findByText("Could not load this Telegram account"),
    ).toBeTruthy();
    expect(connectButton().disabled).toBe(true);
  });

  it("says the link is no good when the token is unknown or expired", async () => {
    mocks.get.mockRejectedValue(ApiError.fromBody(404, {}));
    renderPage();

    expect(await screen.findByText(/Invalid or expired link/)).toBeTruthy();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("offers another try when the account could not be loaded", async () => {
    mocks.get.mockRejectedValueOnce(ApiError.fromBody(503, {}));
    renderPage();

    expect(
      await screen.findByText("Could not load this Telegram account"),
    ).toBeTruthy();
    expect(connectButton().disabled).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("@sam_t (Sam)")).toBeTruthy();
  });
});
