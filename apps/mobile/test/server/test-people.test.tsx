import { QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ORIGIN } from "./gaia";

vi.stubEnv("EXPO_PUBLIC_TEST_SERVER_URL", ORIGIN);
const { PlanOffer } = await import("@/features/billing/PlanOffer");
const { purchaseDesk } = await import("@/features/billing/purchases");
const { ActionSheetHost } = await import("@/components/card-kit/show-actions");
const { signInAsTestPerson } = await import("@/features/test-people/people");
const { subscriptionStatusQuery } = await import(
  "@/features/settings/settings-api"
);
const { queryClient } = await import("@/lib/query-client");

vi.mock("@/features/billing/OfferSheet", () => ({
  TITLE_GROWTH: 1,
  OfferSheet: ({ children, footer }: Record<string, unknown>) => [
    children,
    footer,
  ],
}));
vi.mock("@/features/auth/confirm-sign-out", () => ({
  confirmSignOut: () => undefined,
}));

const SOON = { timeout: 15_000 };
const plan = () =>
  queryClient.fetchQuery({ ...subscriptionStatusQuery, staleTime: 0 });

async function tap(words: string | RegExp) {
  const target = await screen.findByText(words, undefined, SOON);
  await act(async () => {
    fireEvent.click(target);
  });
}

/** Needs a server with the pretend store: scripts/dev/phone-test-server.sh. */
describe("the plan screens, as each test person", () => {
  beforeEach(() => {
    cleanup();
    purchaseDesk.forget();
  });
  const offer = () =>
    render(
      <QueryClientProvider client={queryClient}>
        <PlanOffer source="mobile_settings" onClose={() => undefined} />
        <ActionSheetHost />
      </QueryClientProvider>,
    );

  it.each([
    ["new", "free"],
    ["paying", "pro"],
    ["ended", "free"],
    ["paid_elsewhere", "free"],
  ] as const)("signs in as %s, who is on the %s plan", async (id, expected) => {
    await signInAsTestPerson(id, { startOver: true });
    expect((await plan()).plan_type).toBe(expected);
  });

  it.each([
    ["Pay", "You're all set.", "pro"],
    ["Declined", /That payment didn't go through/, "free"],
    ["Needs approval", "Waiting for approval", "free"],
    ["Paid, but GAIA unreachable", "Almost there", "free"],
  ])(
    "buys as a new person, and answers %s",
    async (answer, shown, expected) => {
      await signInAsTestPerson("new", { startOver: true });
      offer();
      await tap("Subscribe for $33.99 a month");
      await screen.findByText(/TEST STORE: nobody pays/, undefined, SOON);
      await tap(answer);
      await screen.findByText(shown, undefined, SOON);
      expect((await plan()).plan_type).toBe(expected);
    },
  );

  it("turns Pro on with Try again once GAIA can be reached", async () => {
    await signInAsTestPerson("new", { startOver: true });
    offer();
    await tap("Subscribe for $33.99 a month");
    await tap("Paid, but GAIA unreachable");
    await tap("Try again");
    await screen.findByText("You're all set.", undefined, SOON);
    expect((await plan()).plan_type).toBe("pro");
  });

  it("names the other account instead of selling twice", async () => {
    await signInAsTestPerson("paid_elsewhere", { startOver: false });
    offer();
    await tap("Subscribe for $33.99 a month");
    await screen.findByText("Bought on another account", undefined, SOON);
    expect(screen.queryByText(/TEST STORE/)).toBeNull();
  });
});
