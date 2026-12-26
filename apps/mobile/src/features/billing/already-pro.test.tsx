import type { UserSubscriptionStatus } from "@gaia/shared/api/generated";
import { render } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { PurchaseProgress } from "./PurchaseProgress";

let seller: UserSubscriptionStatus["seller"];
vi.mock("./usePlan", () => ({ usePlan: () => ({ status: { seller } }) }));
vi.mock("@/features/auth/confirm-sign-out", () => ({
  confirmSignOut: () => undefined,
}));
vi.mock("sonner-native", () => ({ toast: {} }));
vi.mock("./purchase-desk", () => ({ usePurchaseDesk: () => ({}) }));
vi.mock("./OfferSheet", () => ({
  TITLE_GROWTH: 1,
  OfferSheet: ({ children }: { children: unknown }) => children,
}));

// Someone who paid on the web a moment ago is told so, not only that there is nothing to buy.
it.each([
  ["dodo", "You bought it on the web"],
  ["apple", "You bought it with Apple"],
  [null, "It's on for this account"],
] as const)("says where Pro was bought when %s sold it", (sold, words) => {
  seller = sold;
  const { container } = render(
    <PurchaseProgress
      phase={{ name: "already-pro" }}
      onDone={() => undefined}
      onOpen={() => undefined}
    />,
  );
  expect(container.textContent).toContain(words);
  expect(container.textContent).toContain("See your plan");
});
