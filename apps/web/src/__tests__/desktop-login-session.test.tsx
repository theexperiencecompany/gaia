// @vitest-environment jsdom
/** The Electron splash waits for a ready signal; the login page must send it when no session exists. */

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ComponentProps } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const signalReady = vi.fn();
const openExternal = vi.fn();
const fetchUserInfo = vi.fn();
const redirect = vi.fn();
const replace = vi.fn();
const connectSelfHostServer = vi.fn();
const switchToGaiaCloud = vi.fn();
const getDesktopSettings = vi.fn();

vi.mock("next/navigation", () => ({
  RedirectType: { replace: "replace" },
  redirect: (...args: unknown[]) => redirect(...args),
  useRouter: () => ({ replace, push: vi.fn() }),
}));
vi.mock("next/image", () => ({ default: () => null }));
vi.mock("@/hooks/useElectron", () => ({
  useElectron: () => ({
    isElectron: true,
    openExternal,
    signalReady,
  }),
}));
vi.mock("@/lib/electron/api", () => ({
  getElectronAPI: () => ({
    connectSelfHostServer,
    switchToGaiaCloud,
    getDesktopSettings,
  }),
}));
vi.mock("@/features/auth/api/authApi", () => ({
  authApi: { fetchUserInfo: () => fetchUserInfo() },
}));
// jsdom draws nothing: the animation never arrives, and the card has to work without it.
vi.mock("@gaia/mascot-player", () => ({}));
vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("no animation")));

import { DesktopLoginClient } from "@/app/[locale]/(unindexed)/desktop-login/desktop-login-client";

function openPage(
  props: Partial<ComponentProps<typeof DesktopLoginClient>> = {},
) {
  return render(
    <DesktopLoginClient
      isSelfHosted={false}
      serverFormReason={null}
      hasFailed={false}
      {...props}
    />,
  );
}

function askToConnect(address: string): void {
  const field = screen.getByLabelText("Server address");
  fireEvent.input(field, { target: { value: address } });
  fireEvent.click(screen.getByRole("button", { name: "Connect" }));
}

function settingsWith(selfHostOrigin: string | null) {
  return { settings: { selfHostOrigin }, icons: [] };
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.spyOn(console, "error").mockReturnValue(undefined);
  Element.prototype.animate = vi.fn(
    () => ({ finished: Promise.resolve() }) as unknown as Animation,
  );
  getDesktopSettings.mockResolvedValue(settingsWith(null));
});

describe("DesktopLoginClient", () => {
  it("sends a signed-out self-hosted user to the server's sign-in page", async () => {
    fetchUserInfo.mockRejectedValueOnce(new Error("401"));

    openPage({ isSelfHosted: true });

    await waitFor(() => expect(signalReady).toHaveBeenCalledOnce());
    await waitFor(() =>
      expect(redirect).toHaveBeenCalledWith("/login", "replace"),
    );
  });

  it("hands a valid session straight to the app", async () => {
    fetchUserInfo.mockResolvedValueOnce({});

    openPage();

    await waitFor(() => expect(redirect).toHaveBeenCalledWith("/c", "replace"));
  });

  it("opens Google in the browser, and says what it waits for", async () => {
    fetchUserInfo.mockRejectedValueOnce(new Error("401"));

    openPage();
    fireEvent.click(
      screen.getByRole("button", { name: "Continue with Google" }),
    );

    expect(openExternal).toHaveBeenCalledWith(
      expect.stringMatching(/oauth\/login\/workos\/desktop\?provider=google$/),
    );
    await screen.findByRole("heading", { name: "Pick your account" });
  });

  it("says so when they are back from a sign-in that failed", () => {
    fetchUserInfo.mockRejectedValueOnce(new Error("401"));

    openPage({ hasFailed: true });

    expect(screen.getByText(/That didn’t go through/)).toBeTruthy();
  });

  it("opens the server form from the tray without skipping to the app", async () => {
    fetchUserInfo.mockResolvedValue({});

    openPage({ serverFormReason: "choose" });

    await screen.findByLabelText("Server address");
    expect(signalReady).toHaveBeenCalledOnce();
    expect(redirect).not.toHaveBeenCalled();
    // Somebody signed in goes back to the app, not to a sign-in card.
    fireEvent.click(screen.getByRole("button", { name: "Go back" }));
    expect(replace).toHaveBeenCalledWith("/desktop-login");
  });

  it("shows why the desktop app rejected a server", async () => {
    fetchUserInfo.mockRejectedValueOnce(new Error("401"));
    connectSelfHostServer.mockResolvedValueOnce({
      ok: false,
      error: "No GAIA server answered at this address.",
    });

    openPage();
    fireEvent.click(screen.getByRole("button", { name: "Use my own server" }));
    askToConnect(" gaia.example.com ");

    await screen.findByText("No GAIA server answered at this address.");
    expect(connectSelfHostServer).toHaveBeenCalledWith("gaia.example.com");
    // It takes another address.
    connectSelfHostServer.mockResolvedValueOnce({ ok: true });
    askToConnect("http://192.168.1.20");
    await screen.findByText("Opening your server.");
  });

  it("names the unreachable server and offers GAIA Cloud", async () => {
    getDesktopSettings.mockResolvedValue(
      settingsWith("https://gaia.example.com"),
    );
    fetchUserInfo.mockRejectedValueOnce(new Error("offline"));

    openPage({ serverFormReason: "unreachable" });

    await screen.findByText(/I can’t reach https:\/\/gaia\.example\.com/);
    expect(screen.getByLabelText("Server address")).toHaveProperty(
      "value",
      "https://gaia.example.com",
    );
    expect(
      screen.queryByRole("button", { name: "Continue with Google" }),
    ).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Use GAIA Cloud" }));
    expect(switchToGaiaCloud).toHaveBeenCalledOnce();
  });
});
