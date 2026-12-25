import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { UserSubscriptionStatus } from "../api/generated";
import { chargeCountdown, planFacts } from "./planFacts";

type Row = NonNullable<UserSubscriptionStatus["latest_subscription"]>;

const row: Row = {
  user_id: "ada",
  status: "active",
  next_billing_date: "2027-01-04T12:00:00Z",
  previous_billing_date: "2026-12-04T12:00:00Z",
  created_at: "2026-06-04T12:00:00Z",
};
const paying = (
  seller: "apple" | "dodo",
  subscription: Partial<Row> = {},
): UserSubscriptionStatus => {
  const held = { ...row, ...subscription };
  return {
    user_id: "ada",
    seller,
    plan_type: held.status === "active" ? "pro" : "free",
    subscription: held.status === "active" ? held : null,
    latest_subscription: held,
    price: { amount: 3399, currency: "USD", billing_cycle: "yearly" },
  };
};

beforeEach(() => vi.useFakeTimers({ now: new Date("2026-12-25T12:00:00Z") }));
afterEach(() => vi.useRealTimers());

describe("the facts about someone's billing", () => {
  it("names each date with its year, and how soon the next charge is", () => {
    expect(planFacts(paying("apple"))).toEqual([
      { label: "Billed", value: "Yearly" },
      { label: "Next payment", value: "Jan 4, 2027", detail: "in 10 days" },
      { label: "Last payment", value: "Dec 4, 2026" },
      { label: "Subscribed since", value: "Jun 4, 2026" },
    ]);
  });

  it("promises no next payment to someone who cancelled, or whose card failed", () => {
    const labels = (subscription: Partial<Row>) =>
      planFacts(paying("apple", subscription)).map(({ label }) => label);
    expect(labels({ cancel_at_next_billing_date: true })).toContain("Ends");
    expect(labels({ cancel_at_next_billing_date: true })).not.toContain(
      "Next payment",
    );
    expect(labels({ grace_until: "2026-12-28T00:00:00Z" })).toContain(
      "Stays on until",
    );
    expect(labels({ status: "on_hold" })).not.toContain("Next payment");
    expect(labels({ status: "expired" })).toEqual([
      "Last payment",
      "Subscribed since",
    ]);
  });

  it("never shows the price of a plan bought on the web", () => {
    const facts = planFacts(
      paying("dodo", {
        dodo_subscription_id: "sub_0123456789abcdef",
        recurring_pre_tax_amount: 3000,
      }),
    );
    expect(JSON.stringify(facts)).not.toMatch(/\$|33\.|30\.|3000/);
    expect(facts.at(-1)).toMatchObject({ value: "…89abcdef" });
  });

  it("has none for a self-hosted server, or for someone who never paid", () => {
    expect(planFacts({ user_id: "ada", plan_type: "pro" })).toEqual([]);
    expect(planFacts({ user_id: "ada", plan_type: "free" })).toEqual([]);
  });
});

it.each([
  ["2026-12-25T11:00:00Z", "due today"],
  ["2026-12-26T11:00:00Z", "tomorrow"],
  ["2026-12-20T11:00:00Z", "overdue"],
  [null, null],
])("says a charge on %s is %s", (date, words) => {
  expect(chargeCountdown(date)).toBe(words);
});
