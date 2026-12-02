import { describe, expect, it } from "vitest";

import { describeSubscriptionLifetime } from "./subscriptionLifetime";

const endless = { max_fires: null, fire_count: 0, expires_at: null };

describe("describeSubscriptionLifetime", () => {
  it("says nothing for a watch that never ends", () => {
    expect(describeSubscriptionLifetime(endless)).toBeNull();
  });

  it("counts fires against the cap", () => {
    expect(
      describeSubscriptionLifetime({ ...endless, max_fires: 3, fire_count: 2 }),
    ).toBe("2 of 3 fires");
  });

  it("names a one-shot cap in the singular", () => {
    expect(describeSubscriptionLifetime({ ...endless, max_fires: 1 })).toBe(
      "0 of 1 fire",
    );
  });

  it("gives the deadline on the user's clock", () => {
    expect(
      describeSubscriptionLifetime(
        { ...endless, max_fires: 1, expires_at: "2026-12-02T17:30:00Z" },
        "Asia/Kolkata",
      ),
    ).toBe("0 of 1 fire, ends Wed, Dec 2, 11:00 PM");
  });
});
