import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { PurchaseSheet } from "./PurchaseSheet";

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock("expo-router", () => ({ useRouter: () => router }));
vi.mock("./usePlan", () => ({ usePlan: () => ({ status: undefined }) }));
vi.mock("./purchase-desk", () => ({ usePurchaseDesk: () => ({}) }));
vi.mock("@/features/auth/confirm-sign-out", () => ({
  confirmSignOut: () => undefined,
}));
vi.mock("./OfferSheet", () => ({
  TITLE_GROWTH: 1,
  OfferSheet: ({ children }: { children: unknown }) => children,
}));

// "Get help" replaced the screen underneath, which threw onboarding away.
it("closes itself and opens help over the screen it was on", () => {
  const onDismiss = vi.fn();
  render(
    <PurchaseSheet
      phase={{ name: "other-account", account: null }}
      onDismiss={onDismiss}
    />,
  );
  fireEvent.click(screen.getByText("Get help"));
  expect(onDismiss).toHaveBeenCalledOnce();
  expect(router.push).toHaveBeenCalledWith("/settings/help");
  expect(router.replace).not.toHaveBeenCalled();
});
