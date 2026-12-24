import { afterEach, describe, expect, it, vi } from "vitest";
import type { UserSubscriptionStatus } from "../api/generated";
import { planScreen } from "./planScreen";

type Row = NonNullable<UserSubscriptionStatus["latest_subscription"]>;

const row = (overrides: Partial<Row>): Row => ({
  user_id: "user-1",
  status: "active",
  next_billing_date: "2027-01-04T12:00:00Z",
  ...overrides,
});

const paying = (
  seller: "apple" | "dodo",
  subscription: Partial<Row> = {},
  overrides: Partial<UserSubscriptionStatus> = {},
): UserSubscriptionStatus => {
  const held = row(subscription);
  const isActive = held.status === "active";
  return {
    user_id: "user-1",
    seller,
    plan_type: isActive ? "pro" : "free",
    subscription: isActive ? held : null,
    latest_subscription: held,
    price: { amount: 3399, currency: "USD", billing_cycle: "monthly" },
    ...overrides,
  };
};

const labels = (status: UserSubscriptionStatus) =>
  planScreen(status).actions.map(({ label }) => label);

describe("the plan screen for a plan bought from Apple", () => {
  it("shows the price they pay, the renewal and Apple's own way to change it", () => {
    expect(planScreen(paying("apple"))).toEqual({
      summary: "GAIA Pro",
      title: "GAIA Pro",
      lines: ["$33.99 a month. Renews Jan 4.", "Bought with Apple."],
      problem: null,
      actions: [{ kind: "apple", label: "Change or cancel" }],
    });
  });

  it("shows another currency and a yearly plan as Apple charged them", () => {
    const status = paying(
      "apple",
      {},
      { price: { amount: 399900, currency: "INR", billing_cycle: "yearly" } },
    );
    expect(planScreen(status).lines[0]).toBe("₹3,999.00 a year. Renews Jan 4.");
  });

  it("says when a change of cycle starts", () => {
    const toYearly = paying("apple", {}, { next_billing_cycle: "yearly" });
    const toMonthly = paying("apple", {}, { next_billing_cycle: "monthly" });
    expect(planScreen(toYearly).lines).toContain("Yearly starts on Jan 4.");
    expect(planScreen(toMonthly).lines).toContain("Monthly starts on Jan 4.");
  });

  it("says when it ends once renewal is off", () => {
    const status = paying("apple", { cancel_at_next_billing_date: true });
    expect(planScreen(status)).toMatchObject({
      summary: "Ends Jan 4",
      lines: [
        "Ends Jan 4. You keep everything until then.",
        "Bought with Apple.",
      ],
    });
    expect(labels(status)).toEqual(["Turn renewal back on"]);
  });

  it("asks for a working card before the grace period runs out", () => {
    const status = paying("apple", { grace_until: "2027-01-07T00:00:00Z" });
    expect(planScreen(status)).toMatchObject({
      summary: "Payment problem",
      problem: "Apple couldn't take your last payment.",
      lines: [
        "GAIA stays on until Jan 7. Update your payment method to keep it.",
      ],
    });
    expect(labels(status)).toEqual(["Fix payment"]);
  });

  it("tells a held, a refunded and a finished plan apart", () => {
    const held = paying("apple", { status: "on_hold" });
    expect(planScreen(held)).toMatchObject({
      title: "GAIA Pro is paused",
      problem: "Apple couldn't take your payment.",
    });
    expect(labels(held)).toEqual(["Fix payment"]);

    const refunded = planScreen(paying("apple", { status: "cancelled" }));
    expect(refunded.lines).toEqual(["Apple refunded your last payment."]);
    const finished = planScreen(paying("apple", { status: "expired" }));
    expect(finished).toMatchObject({
      summary: "Not subscribed",
      title: "GAIA Pro has ended",
      actions: [],
    });
  });
});

describe("the plan screen for a plan bought on the web", () => {
  it.each([
    {},
    { cancel_at_next_billing_date: true },
    { status: "on_hold" as const },
    { status: "expired" as const },
  ])("never shows a price or a way to buy there: %o", (subscription) => {
    const text = JSON.stringify(planScreen(paying("dodo", subscription)));
    expect(text).not.toMatch(/\$|33|http|heygaia/);
  });

  it("offers to cancel the renewal, naming the day they keep it until", () => {
    const { lines, actions } = planScreen(paying("dodo"));
    expect(lines[0]).toBe("Bought on the web. Renews Jan 4.");
    expect(actions).toEqual([
      { kind: "cancel-web", label: "Cancel renewal", keepsProUntil: "Jan 4" },
    ]);
  });

  it("offers nothing more once it is cancelled", () => {
    const status = paying("dodo", { cancel_at_next_billing_date: true });
    expect(planScreen(status).summary).toBe("Ends Jan 4");
    expect(labels(status)).toEqual([]);
  });

  it("says a failed payment is fixed where they subscribed", () => {
    const { problem, actions } = planScreen(
      paying("dodo", { status: "on_hold" }),
    );
    expect(problem).toBe("Your last payment didn't go through.");
    expect(actions).toEqual([]);
  });
});

describe("the plan screen for everyone else", () => {
  afterEach(() => vi.unstubAllEnvs());

  it.each(["apple", "dodo"] as const)(
    "lets someone paying twice end either one, %s being the newer",
    (seller) => {
      const status = paying(
        seller,
        {},
        { also_paying: seller === "apple" ? "dodo" : "apple" },
      );
      expect(planScreen(status).problem).toBe("You're paying for GAIA twice.");
      expect(labels(status)).toEqual(["End the Apple one", "End the web one"]);
    },
  );

  it("reads a self-hosted server as included, not as unpaid", () => {
    expect(planScreen({ user_id: "user-1", plan_type: "pro" })).toMatchObject({
      summary: "Included",
      actions: [],
    });
  });

  it("reads someone who never paid as not subscribed", () => {
    expect(planScreen({ user_id: "user-1", plan_type: "free" })).toMatchObject({
      summary: "Not subscribed",
      lines: ["You'll need GAIA Pro to chat."],
    });
  });

  it("names the day it is where they are", async () => {
    vi.stubEnv("TZ", "America/Los_Angeles");
    vi.resetModules();
    const { planScreen } = await import("./planScreen");
    const midnight = { next_billing_date: "2027-01-04T00:00:00Z" };
    expect(planScreen(paying("dodo", midnight)).lines[0]).toBe(
      "Bought on the web. Renews Jan 3.",
    );
  });

  it("claims no date it was not given", () => {
    const undated = { next_billing_date: null };
    expect(planScreen(paying("dodo", undated)).lines[0]).toBe(
      "Bought on the web.",
    );
    expect(planScreen(paying("apple", undated)).lines[0]).toBe(
      "$33.99 a month.",
    );
  });
});
