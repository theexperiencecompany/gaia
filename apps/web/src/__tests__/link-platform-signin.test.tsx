// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { redirect } from "next/navigation";
import { beforeEach, describe, expect, it, vi } from "vitest";

import LinkPlatformClient from "@/app/[locale]/(main)/auth/link-platform/client";

const session = vi.hoisted(() => ({
  isAuthenticated: false,
  isSignedOut: false,
}));

vi.mock("next/navigation", () => ({
  redirect: vi.fn(),
  RedirectType: { replace: "replace" },
}));

vi.mock("@/features/auth/hooks/useCurrentUser", () => ({
  useIsSignedOut: () => session.isSignedOut,
}));

vi.mock("@/features/auth/hooks/useLinkPlatform", () => ({
  useLinkPlatform: () => ({
    isAuthenticated: session.isAuthenticated,
    hasHydrated: true,
    config: { name: "Telegram", iconSrc: "/telegram.svg" },
    chatAccount: { data: undefined, error: null },
    gaiaEmail: undefined,
    error: null,
    isLinking: false,
    isLinked: false,
    handleLink: vi.fn(),
  }),
}));

beforeEach(() => {
  vi.mocked(redirect).mockReset();
});

describe("link-platform sign-in", () => {
  it("waits for the session check instead of sending a signed-in person to login", () => {
    Object.assign(session, { isAuthenticated: false, isSignedOut: false });

    render(<LinkPlatformClient platform="telegram" token="tok_1" />);

    expect(redirect).not.toHaveBeenCalled();
    expect(screen.queryByText("Connect Telegram to GAIA")).toBeNull();
  });

  it("sends a signed-out visitor to login, and back to this link", () => {
    Object.assign(session, { isAuthenticated: false, isSignedOut: true });

    render(<LinkPlatformClient platform="telegram" token="tok_1" />);

    expect(redirect).toHaveBeenCalledWith(
      "/login?return_url=%2Fauth%2Flink-platform%3Fplatform%3Dtelegram%26token%3Dtok_1",
      "replace",
    );
  });
});
