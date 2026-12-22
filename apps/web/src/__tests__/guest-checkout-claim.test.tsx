// @vitest-environment jsdom
/**
 * A visitor pays on /demo before having an account. /welcome must ask them to
 * sign up, then attach that payment, and never lose or repeat the charge.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  user: null as { user_id: string } | null,
  push: vi.fn(),
  replace: vi.fn(),
  redirect: vi.fn(),
  refetch: vi.fn(async () => undefined),
  claim: vi.fn(),
  create: vi.fn(),
}));

const router = { push: mocks.push, replace: mocks.replace };
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  redirect: mocks.redirect,
  RedirectType: { replace: "replace" },
}));
vi.mock("@/features/auth/hooks/useCurrentUser", () => ({
  useCurrentUser: () => mocks.user,
}));
vi.mock("@/features/pricing/hooks/usePricing", () => ({
  useUserSubscriptionStatus: () => ({ refetch: mocks.refetch }),
}));
vi.mock("@/features/pricing/api/pricingApi", () => ({
  pricingApi: {
    claimGuestCheckout: mocks.claim,
    createGuestCheckout: mocks.create,
  },
}));

import { useGuestCheckout } from "@/features/pricing/hooks/useGuestCheckout";
import { useGuestCheckoutClaim } from "@/features/pricing/hooks/useGuestCheckoutClaim";
import {
  readGuestCheckout,
  writeGuestCheckout,
} from "@/features/pricing/lib/guestCheckout";

const CHECKOUT = {
  sessionId: "cks_guest",
  claimToken: "token",
  returnedPaid: false,
};

function returnFromDodo(query: string): void {
  window.history.replaceState(null, "", `/welcome${query}`);
}

describe("claiming a guest checkout on /welcome", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    mocks.user = null;
    returnFromDodo("?status=active&email=payer%40example.com");
  });

  it("asks a paid visitor for an account and remembers they paid", async () => {
    writeGuestCheckout(CHECKOUT);

    const { result } = renderHook(() => useGuestCheckoutClaim());

    await waitFor(() => expect(result.current.phase).toBe("needsAccount"));
    expect(readGuestCheckout()?.returnedPaid).toBe(true);
    expect(mocks.claim).not.toHaveBeenCalled();
    expect(window.location.search).toBe("");
  });

  it("claims once signed in, refreshes the plan, then opens onboarding", async () => {
    writeGuestCheckout(CHECKOUT);
    mocks.user = { user_id: "user_new" };
    mocks.claim.mockResolvedValue({ payment_completed: true });

    renderHook(() => useGuestCheckoutClaim());

    await waitFor(() =>
      expect(mocks.replace).toHaveBeenCalledWith("/onboarding"),
    );
    expect(mocks.claim).toHaveBeenCalledExactlyOnceWith({
      checkout_session_id: "cks_guest",
      claim_token: "token",
    });
    expect(mocks.refetch).toHaveBeenCalled();
    expect(readGuestCheckout()).toBeNull();
  });

  it("lets go of a checkout the server says was never paid", async () => {
    returnFromDodo("");
    writeGuestCheckout(CHECKOUT);
    mocks.user = { user_id: "user_new" };
    mocks.claim.mockResolvedValue({ payment_completed: false });

    renderHook(() => useGuestCheckoutClaim());

    await waitFor(() =>
      expect(mocks.replace).toHaveBeenCalledWith("/onboarding"),
    );
    expect(readGuestCheckout()).toBeNull();
  });

  it("keeps the token when a claim fails, until they choose to move on", async () => {
    returnFromDodo("");
    writeGuestCheckout(CHECKOUT);
    mocks.user = { user_id: "user_new" };
    mocks.claim.mockRejectedValue(new Error("network"));

    const { result } = renderHook(() => useGuestCheckoutClaim());

    await waitFor(() => expect(result.current.phase).toBe("failed"));
    expect(readGuestCheckout()).not.toBeNull();
    act(() => result.current.skip());
    expect(readGuestCheckout()).toBeNull();
    expect(mocks.replace).toHaveBeenCalledWith("/onboarding");
  });

  it("sends a visitor with nothing to claim on to the app", async () => {
    renderHook(() => useGuestCheckoutClaim());

    await waitFor(() =>
      expect(mocks.redirect).toHaveBeenCalledWith("/onboarding", "replace"),
    );
    expect(mocks.claim).not.toHaveBeenCalled();
  });

  it("does not ask for an account when the charge failed", async () => {
    returnFromDodo("?status=failed");
    writeGuestCheckout(CHECKOUT);

    const { result } = renderHook(() => useGuestCheckoutClaim());

    await waitFor(() => expect(result.current.phase).toBe("notPaid"));
    expect(readGuestCheckout()?.returnedPaid).toBe(false);
  });

  it("never opens a second checkout while a paid one is unclaimed", async () => {
    writeGuestCheckout({ ...CHECKOUT, returnedPaid: true });

    const { result } = renderHook(() => useGuestCheckout());
    await act(() => result.current.start("demo"));

    expect(mocks.push).toHaveBeenCalledWith("/welcome");
    expect(mocks.create).not.toHaveBeenCalled();
  });
});
