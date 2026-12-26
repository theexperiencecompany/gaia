// @vitest-environment jsdom
/** Sign in goes to the login page, which knows how this server signs people in, and comes back. */

import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { push, electron } = vi.hoisted(() => ({
  push: vi.fn(),
  electron: { isElectron: false },
}));

vi.mock("@/i18n/navigation", () => ({
  usePathname: () => "/c",
  useRouter: () => ({ push }),
}));
vi.mock("@/hooks/useElectron", () => ({
  useElectron: () => electron,
}));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));

import LoginModal from "@/features/auth/components/LoginModal";
import { useLoginModalStore } from "@/stores/loginModalStore";

beforeEach(() => {
  useLoginModalStore.setState({ open: true });
  window.history.pushState({}, "", "/c/abc?tab=files");
});

afterEach(() => {
  vi.clearAllMocks();
  electron.isElectron = false;
});

async function pressSignIn(): Promise<void> {
  render(<LoginModal />);
  fireEvent.click(await screen.findByRole("button", { name: /sign in/i }));
}

describe("LoginModal", () => {
  it("opens the login page and keeps where they were", async () => {
    await pressSignIn();

    expect(push).toHaveBeenCalledWith(
      `/login?return_url=${encodeURIComponent("/c/abc?tab=files")}`,
    );
    expect(useLoginModalStore.getState().open).toBe(false);
  });

  it("opens the desktop app's own sign-in in the desktop app", async () => {
    electron.isElectron = true;

    await pressSignIn();

    expect(push).toHaveBeenCalledWith("/desktop-login");
    expect(useLoginModalStore.getState().open).toBe(false);
  });
});
