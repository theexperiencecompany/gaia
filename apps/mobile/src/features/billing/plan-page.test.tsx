import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import PlanRoute from "@/app/settings/plan";
import { answering } from "./dev/preview-client";
import { previewDesk } from "./dev/preview-desk";
import { PLAN_STATES } from "./dev/states";
import { PurchaseDeskContext } from "./purchase-desk";

vi.mock("./store", () => ({ HAS_STORE: true, store: {} }));
vi.mock("@/features/auth/confirm-sign-out", () => ({
  confirmSignOut: () => undefined,
}));

const open = (name: keyof typeof PLAN_STATES) =>
  render(
    <QueryClientProvider client={answering(PLAN_STATES[name])}>
      <PurchaseDeskContext value={previewDesk({ name: "idle" })}>
        <PlanRoute />
      </PurchaseDeskContext>
    </QueryClientProvider>,
  ).container.textContent;

it("tells someone paying Apple the price, the dates, who bills it and what they get", () => {
  const page = open("apple");
  expect(page).toContain("$33.99 a month");
  expect(page).toContain("Bought with Apple.");
  expect(page).toContain("BilledMonthly");
  expect(page).toContain("Next paymentin 21 days");
  expect(page).toContain("Subscribed since");
  expect(screen.getByText("Workflows that run without you")).toBeTruthy();
  expect(screen.getByText("Change or cancel")).toBeTruthy();
});

// App Store rules: a plan bought on the web shows no price and no way to pay there.
it("shows a plan bought on the web without its price", () => {
  const page = open("web");
  expect(page).toContain("Bought on the web.");
  expect(page).toContain("Subscription ID");
  expect(page).not.toMatch(/\$|33\.99/);
});

it("shows someone without Pro what it includes, and claims no billing", () => {
  const page = open("none");
  expect(screen.getByText("See plans")).toBeTruthy();
  expect(screen.getByText("What Pro includes")).toBeTruthy();
  expect(page).not.toContain("Billing");
});

it("sells nothing on a self-hosted server", () => {
  const page = open("self-hosted");
  expect(page).toContain("Your server includes everything.");
  expect(page).not.toMatch(/Pro includes|See plans|Restore|Billing/);
});
