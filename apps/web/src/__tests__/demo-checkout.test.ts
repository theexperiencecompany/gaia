// @vitest-environment jsdom
/** Who the /demo button sells to: a guest, an account with no plan, and never someone who already paid. */
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  user: undefined as { user_id: string } | undefined,
  isGuest: false,
  push: vi.fn(),
  guestStart: vi.fn(),
  accountStart: vi.fn(),
}));

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: mocks.push }) }));
vi.mock("@/features/auth/hooks/useCurrentUser", () => ({
  useCurrentUser: () => mocks.user,
  useIsGuest: () => mocks.isGuest,
}));
vi.mock("@/features/pricing/hooks/useGuestCheckout", () => ({
  useGuestCheckout: () => ({ isStarting: false, start: mocks.guestStart }),
}));
vi.mock("@/features/pricing/hooks/useIsPaid", () => ({
  useIsPaid: () => ({ isPaid: false, isUnknown: false }),
}));
vi.mock("@/features/pricing/hooks/usePricingCardCta", () => ({
  usePricingCardCta: () => ({
    isCtaDisabled: false,
    onGetStarted: mocks.accountStart,
  }),
}));
vi.mock("@/features/pricing/hooks/useProMonthlyPlan", () => ({
  useProMonthlyPlan: () => ({
    plan: { amount: 3000, dodo_product_id: "prod_pro" },
  }),
}));

import { useDemoCheckout } from "@/features/demo/hooks/useDemoCheckout";
import { addGuestCheckoutProof } from "@/features/pricing/lib/guestCheckout";

describe("the /demo checkout button", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    mocks.user = undefined;
    mocks.isGuest = false;
  });

  it("waits until it knows the visitor has no account", () => {
    const { result, rerender } = renderHook(() => useDemoCheckout());
    expect(result.current.isDisabled).toBe(true);

    mocks.isGuest = true;
    rerender();
    expect(result.current.isDisabled).toBe(false);
  });

  it("opens checkout on the account of someone signed in", async () => {
    mocks.user = { user_id: "user_1" };

    const { result } = renderHook(() => useDemoCheckout());
    await act(() => result.current.start());

    expect(mocks.accountStart).toHaveBeenCalled();
    expect(mocks.guestStart).not.toHaveBeenCalled();
  });

  it("finishes a payment made as a guest instead of charging again", async () => {
    mocks.user = { user_id: "user_1" };
    addGuestCheckoutProof({ sessionId: "cks", claimToken: "token" }, "paid");

    const { result } = renderHook(() => useDemoCheckout());
    await act(() => result.current.start());

    expect(mocks.push).toHaveBeenCalledWith("/welcome");
    expect(mocks.accountStart).not.toHaveBeenCalled();
  });
});
