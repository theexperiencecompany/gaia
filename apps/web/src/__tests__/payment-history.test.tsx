// @vitest-environment jsdom
/** A charge that failed is not shown as one that was paid. */
import type { PaymentHistoryEntry } from "@shared/api/generated";
import { render } from "@testing-library/react";
import { expect, it, vi } from "vitest";

const charge = (status: string): PaymentHistoryEntry => ({
  payment_id: `pay_${status}`,
  status,
  amount: 3000,
  currency: "USD",
  created_at: "2026-12-24T01:43:12Z",
  payment_method: "card",
});
let history: PaymentHistoryEntry[];

vi.mock("@/i18n/navigation", () => ({ useRouter: () => ({}) }));
vi.mock("@/features/settings/hooks/usePaymentHistory", () => ({
  usePaymentHistory: () => ({ data: history }),
}));

import { SubscriptionBillingSection } from "@/features/settings/components/SubscriptionBillingSection";

const shown = (status: string) => {
  history = [charge(status)];
  const { container } = render(
    <SubscriptionBillingSection
      billingCycle="monthly"
      nextBillingLabel={null}
    />,
  );
  return container.textContent ?? "";
};

it("names a failed charge and offers no invoice for it", () => {
  const row = shown("failed");
  expect(row).toContain("Failed");
  expect(row).not.toContain("Download");
});

it("offers the invoice of a paid one", () => {
  const row = shown("succeeded");
  expect(row).toContain("Download");
  expect(row).not.toContain("Failed");
});
