// @vitest-environment jsdom
/** The web plan page for someone Apple charges: it explains, and never offers what only Apple can do. */
import type {
  PlanResponse,
  SubscriptionDocument,
  UserSubscriptionStatus,
} from "@shared/api/generated";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

let status: UserSubscriptionStatus;

const webPlans = [
  { plan_type: "pro", duration: "monthly", amount: 3000, currency: "USD" },
  { plan_type: "pro", duration: "yearly", amount: 30000, currency: "USD" },
] as PlanResponse[];

vi.mock("@/features/pricing/hooks/usePricing", () => ({
  useIsSubscriptionStatusUnknown: () => false,
  usePricing: () => ({ plans: webPlans }),
  useUserSubscriptionStatus: () => ({ data: status, refetch: vi.fn() }),
}));

vi.mock("@/features/settings/hooks/usePaymentHistory", () => ({
  usePaymentHistory: () => ({ data: [] }),
}));

import { SubscriptionSettings } from "@/features/settings/components/SubscriptionSettings";

const apple: SubscriptionDocument = {
  id: "row-1",
  user_id: "user-1",
  apple_original_transaction_id: "2000000001",
  status: "active",
  next_billing_date: "2027-01-04T00:00:00Z",
};

function paysApple(
  subscription: Partial<SubscriptionDocument> = {},
  overrides: Partial<UserSubscriptionStatus> = {},
): UserSubscriptionStatus {
  const row = { ...apple, ...subscription };
  return {
    user_id: "user-1",
    is_subscribed: row.status === "active",
    subscription: row.status === "active" ? row : null,
    latest_subscription: row,
    seller: "apple",
    price: { amount: 3399, currency: "USD", billing_cycle: "monthly" },
    ...overrides,
  } as UserSubscriptionStatus;
}

function page(next: UserSubscriptionStatus): string {
  status = next;
  const { container } = render(<SubscriptionSettings />);
  return container.textContent ?? "";
}

describe("the plan page of someone who bought through Apple", () => {
  beforeEach(() => vi.clearAllMocks());

  it("names Apple, what they pay, the web price and how to switch", () => {
    const text = page(paysApple());

    expect(text).toContain("$33.99 a month");
    expect(text).toContain(
      "Managed by Apple. GAIA is $30 a month here on the web. To switch, turn off renewal with Apple, keep GAIA until January 4, 2027, then subscribe here.",
    );
    expect(
      screen
        .getByText("Open Apple subscriptions")
        .closest("a")
        ?.getAttribute("href"),
    ).toBe("https://apps.apple.com/account/subscriptions");
  });

  it("offers nothing here that only Apple can do", () => {
    page(paysApple());

    for (const label of ["Cancel subscription", "Manage billing", "View plans"])
      expect(screen.queryByText(label)).toBeNull();
  });

  it("compares a yearly plan with the yearly web price", () => {
    const text = page(
      paysApple(
        {},
        {
          price: { amount: 33999, currency: "USD", billing_cycle: "yearly" },
        },
      ),
    );

    expect(text).toContain("$339.99 a year");
    expect(text).toContain("GAIA is $300 a year here on the web.");
  });

  it("says until when they keep it once renewal is off", () => {
    const text = page(paysApple({ cancel_at_next_billing_date: true }));

    expect(text).toContain("Cancelling");
    expect(text).toContain("you keep GAIA until January 4, 2027");
  });

  it("asks for a new card before the grace period runs out", () => {
    const text = page(paysApple({ grace_until: "2027-01-07T00:00:00Z" }));

    expect(text).toContain(
      "Update your payment method with Apple by January 7, 2027 to keep Pro.",
    );
  });

  it("sends a failed payment to Apple, not to our billing portal", () => {
    const text = page(paysApple({ status: "on_hold" }));

    expect(text).toContain("Payment failed");
    expect(text).toContain("with Apple to get Pro back");
    expect(screen.queryByText("Manage billing")).toBeNull();
  });

  it("offers the web plans once it has ended", () => {
    const text = page(paysApple({ status: "expired" }));

    expect(text).toContain("Your subscription through Apple has ended.");
    expect(text).not.toContain("33.99");
    expect(screen.getByText("View plans")).toBeTruthy();
    expect(screen.queryByText("Open Apple subscriptions")).toBeNull();
  });
});

describe("the plan page of someone paying both", () => {
  it("lets them end either one when Apple's is the newer", () => {
    const text = page(paysApple({}, { also_paying: "dodo" }));

    expect(text).toContain("You also pay for GAIA here on the web");
    expect(screen.getByText("Manage billing")).toBeTruthy();
    expect(screen.getByText("Open Apple subscriptions")).toBeTruthy();
  });

  it("lets them end either one when the web's is the newer", () => {
    page(
      paysApple(
        { apple_original_transaction_id: null, dodo_subscription_id: "sub_1" },
        { seller: "dodo", also_paying: "apple" },
      ),
    );

    expect(screen.getByText("You also pay through Apple")).toBeTruthy();
    expect(screen.getByText("Open Apple subscriptions")).toBeTruthy();
    expect(screen.getAllByText("Cancel subscription").length).toBeGreaterThan(
      0,
    );
  });
});
