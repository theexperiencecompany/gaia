// @vitest-environment jsdom
/**
 * A visitor pays on /demo before having an account. /welcome must ask them to
 * sign up, then attach that payment, and never lose or repeat the charge.
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { StrictMode } from "react";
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
  addGuestCheckoutProof,
  readGuestCheckout,
} from "@/features/pricing/lib/guestCheckout";

const PROOF = { sessionId: "cks_guest", claimToken: "token" };
const OTHER_PROOF = { sessionId: "cks_other_tab", claimToken: "other" };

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
    addGuestCheckoutProof(PROOF, "open");

    const { result } = renderHook(() => useGuestCheckoutClaim());

    await waitFor(() => expect(result.current.phase).toBe("needsAccount"));
    expect(readGuestCheckout()?.status).toBe("paid");
    expect(mocks.claim).not.toHaveBeenCalled();
    expect(window.location.search).toBe("");
  });

  it("claims once signed in, refreshes the plan, then opens onboarding", async () => {
    addGuestCheckoutProof(PROOF, "open");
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

  it("moves on from a checkout that is not paid yet, but keeps its proof", async () => {
    returnFromDodo("");
    addGuestCheckoutProof(PROOF, "open");
    mocks.user = { user_id: "user_new" };
    mocks.claim.mockResolvedValue({ payment_completed: false });

    renderHook(() => useGuestCheckoutClaim());

    await waitFor(() =>
      expect(mocks.replace).toHaveBeenCalledWith("/onboarding"),
    );
    expect(readGuestCheckout()).toEqual({
      proofs: [PROOF],
      status: "setAside",
    });
  });

  it("keeps the token when a claim fails, until they choose to move on", async () => {
    returnFromDodo("");
    addGuestCheckoutProof(PROOF, "open");
    mocks.user = { user_id: "user_new" };
    mocks.claim.mockRejectedValue(new Error("network"));

    const { result } = renderHook(() => useGuestCheckoutClaim());

    await waitFor(() => expect(result.current.phase).toBe("failed"));
    expect(readGuestCheckout()).not.toBeNull();
    act(() => result.current.skip());
    expect(readGuestCheckout()?.status).toBe("setAside");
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
    addGuestCheckoutProof(PROOF, "open");

    const { result } = renderHook(() => useGuestCheckoutClaim());

    await waitFor(() => expect(result.current.phase).toBe("notPaid"));
    expect(readGuestCheckout()?.status).toBe("open");
  });

  it("keeps saying the charge failed when React replays the mount effect", async () => {
    returnFromDodo("?status=failed");
    addGuestCheckoutProof(PROOF, "open");

    const { result } = renderHook(() => useGuestCheckoutClaim(), {
      wrapper: StrictMode,
    });

    await waitFor(() => expect(result.current.phase).toBe("notPaid"));
    expect(readGuestCheckout()?.status).toBe("open");
  });

  it("claims from the emailed link on a device that never saw the checkout", async () => {
    returnFromDodo("?claim=signed-token");
    mocks.user = { user_id: "user_new" };
    mocks.claim.mockResolvedValue({ payment_completed: true });

    renderHook(() => useGuestCheckoutClaim());

    await waitFor(() =>
      expect(mocks.replace).toHaveBeenCalledWith("/onboarding"),
    );
    expect(mocks.claim).toHaveBeenCalledExactlyOnceWith({
      checkout_session_id: null,
      claim_token: "signed-token",
    });
    expect(window.location.search).toBe("");
  });

  it("holds the emailed link through sign-up on that device", async () => {
    returnFromDodo("?claim=signed-token");

    const { result } = renderHook(() => useGuestCheckoutClaim());

    await waitFor(() => expect(result.current.phase).toBe("needsAccount"));
    expect(readGuestCheckout()).toEqual({
      proofs: [{ sessionId: null, claimToken: "signed-token" }],
      status: "paid",
    });
  });

  it("claims the tab that paid when another tab started a later checkout", async () => {
    addGuestCheckoutProof(PROOF, "open");
    addGuestCheckoutProof(OTHER_PROOF, "open");
    mocks.user = { user_id: "user_new" };
    mocks.claim.mockImplementation(
      async ({ claim_token }: { claim_token: string }) => {
        if (claim_token === OTHER_PROOF.claimToken) throw new Error("refused");
        return { payment_completed: true };
      },
    );

    renderHook(() => useGuestCheckoutClaim());

    await waitFor(() =>
      expect(mocks.replace).toHaveBeenCalledWith("/onboarding"),
    );
    expect(readGuestCheckout()).toBeNull();
  });

  it("lets them press the button again after coming Back from checkout", async () => {
    mocks.create.mockResolvedValue({
      checkout_session_id: PROOF.sessionId,
      claim_token: PROOF.claimToken,
      checkout_url: "#dodo",
    });
    const { result } = renderHook(() => useGuestCheckout());
    await act(() => result.current.start("demo"));
    expect(result.current.isStarting).toBe(true);

    act(() => {
      window.dispatchEvent(
        new PageTransitionEvent("pageshow", { persisted: true }),
      );
    });

    expect(result.current.isStarting).toBe(false);
    expect(readGuestCheckout()).toEqual({ proofs: [PROOF], status: "open" });
  });

  it("never opens a second checkout while a paid one is unclaimed", async () => {
    addGuestCheckoutProof(PROOF, "paid");

    const { result } = renderHook(() => useGuestCheckout());
    await act(() => result.current.start("demo"));

    expect(mocks.push).toHaveBeenCalledWith("/welcome");
    expect(mocks.create).not.toHaveBeenCalled();
  });
});
