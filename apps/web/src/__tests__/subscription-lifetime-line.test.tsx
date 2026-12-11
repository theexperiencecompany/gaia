// @vitest-environment jsdom
/** A tracked todo's watch row says how the watch ends, and only for a watch that ends. */
import type { TriggerSubscriptionView } from "@shared/api/generated";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { SubscriptionLifetimeLine } from "@/features/todo/components/SubscriptionLifetimeLine";

const endless: TriggerSubscriptionView = {
  id: "sub-1",
  trigger_name: "gmail_new_message",
  action: "execute",
  resolution: "account",
  status: "active",
  match: "all",
  account_id: null,
  composio_trigger_ids: [],
  conditions: [],
  cooldown_seconds: 0,
  created_at: "2026-12-02T09:00:00Z",
  gate: null,
  trigger_data: {},
  max_fires: null,
  fire_count: 0,
  repeat_claims: {},
  repeat_cooldown: null,
  expires_at: null,
};

describe("SubscriptionLifetimeLine", () => {
  it("shows a capped, dated watch's fires so far and its deadline", () => {
    render(
      <SubscriptionLifetimeLine
        subscription={{
          ...endless,
          max_fires: 3,
          fire_count: 2,
          expires_at: "2026-12-02T17:30:00Z",
        }}
        timeZone="Asia/Kolkata"
      />,
    );

    expect(screen.getByText(/^2 of 3 fires, ends .*11:00/)).toBeTruthy();
  });

  it("renders nothing for a watch that never ends", () => {
    const { container } = render(
      <SubscriptionLifetimeLine subscription={endless} />,
    );

    expect(container.innerHTML).toBe("");
  });

  it("only informs, so it shows no disclosure chevron", () => {
    const { container } = render(
      <SubscriptionLifetimeLine subscription={{ ...endless, max_fires: 1 }} />,
    );

    expect(container.querySelectorAll("svg")).toHaveLength(1);
  });
});
