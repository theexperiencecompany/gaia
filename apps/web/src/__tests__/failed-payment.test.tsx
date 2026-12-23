// @vitest-environment jsdom
/** Someone whose card failed is sent to fix it, never to buy a second subscription. */
import type {
  SubscriptionDocument,
  UserSubscriptionStatus,
} from "@shared/api/generated";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const push = vi.fn();
let latest: Partial<SubscriptionDocument>;

vi.mock("@/i18n/navigation", () => ({ useRouter: () => ({ push }) }));

vi.mock("@/features/pricing/hooks/usePricing", () => ({
  useIsSubscriptionStatusUnknown: () => false,
  useUserSubscriptionStatus: () => ({
    data: {
      user_id: "user-1",
      is_subscribed: false,
      plan_type: "free",
      has_ever_subscribed: true,
      latest_subscription: latest,
    } as UserSubscriptionStatus,
    refetch: vi.fn(),
  }),
}));

vi.mock("@/features/settings/hooks/usePaymentHistory", () => ({
  usePaymentHistory: () => ({ data: [] }),
}));

import { PaywallNotice } from "@/features/chat/components/composer/PaywallNotice";
import { SubscriptionSettings } from "@/features/settings/components/SubscriptionSettings";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";

const textOf = (container: HTMLElement) => container.textContent ?? "";

describe("a subscription on hold after a failed payment", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useUpgradeModalStore.getState().closeModal({ force: true });
    latest = { dodo_subscription_id: "sub_1", status: "on_hold" };
  });

  it("opens the plan page from the line above the composer", () => {
    const { container } = render(<PaywallNotice />);
    expect(textOf(container)).toContain("Your last payment didn't go through");

    fireEvent.click(screen.getByRole("button", { name: "Fix payment" }));
    expect(push).toHaveBeenCalledWith("/settings/subscription");
    expect(useUpgradeModalStore.getState().open).toBe(false);
  });

  it("offers a new payment method on the plan page, and no plan to buy", () => {
    render(<SubscriptionSettings />);
    expect(
      screen.getByRole("button", { name: "Update payment method" }),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "View plans" })).toBeNull();
  });
});

describe("a subscription that is over", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useUpgradeModalStore.getState().closeModal({ force: true });
  });

  it.each(["expired", "cancelled", "failed"] as const)(
    "is bought again when %s, not repaired",
    (status) => {
      latest = { dodo_subscription_id: "sub_1", status };

      const { container, unmount } = render(<PaywallNotice />);
      fireEvent.click(screen.getByRole("button", { name: "Resubscribe" }));
      expect(textOf(container)).toContain("Your subscription ended");
      expect(useUpgradeModalStore.getState().open).toBe(true);
      expect(push).not.toHaveBeenCalled();
      unmount();

      render(<SubscriptionSettings />);
      expect(screen.getByRole("button", { name: "View plans" })).toBeTruthy();
      expect(
        screen.queryByRole("button", { name: "Update payment method" }),
      ).toBeNull();
    },
  );
});
