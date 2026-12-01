// @vitest-environment jsdom

import { formatDate } from "@shared/utils";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import RateLimitCard from "./RateLimitCard";

vi.mock("@/features/settings/hooks/useSetupStatus", () => ({
  useDeployment: () => ({ bills: true }),
}));

const TASK_SIZE_STOP =
  "This request hit its safety ceiling, so I'm stopping here with what I have so far. Try splitting the task into smaller steps.";

describe("RateLimitCard", () => {
  it("tells a pro user which wall bound instead of a generic daily count", () => {
    render(
      <RateLimitCard
        data={{
          feature: "task_size",
          feature_title: "Task Size",
          current_plan: "pro",
          plan_required: null,
          reset_time: null,
          message: TASK_SIZE_STOP,
        }}
      />,
    );

    expect(screen.getByText(TASK_SIZE_STOP)).toBeDefined();
    expect(screen.queryByText(/GAIA plan limit/)).toBeNull();
    expect(screen.queryByText(/Resets in/)).toBeNull();
  });

  it("names the day a monthly pause lifts instead of counting hundreds of hours", () => {
    const reset = new Date(Date.now() + 20 * 24 * 60 * 60 * 1000).toISOString();
    render(
      <RateLimitCard
        data={{
          feature: "monthly_usage",
          feature_title: "Monthly Usage",
          current_plan: "pro",
          plan_required: null,
          reset_time: reset,
          message: "You've used this month's AI usage allowance.",
        }}
      />,
    );

    expect(screen.getByText(`Resets on ${formatDate(reset)}`)).toBeDefined();
    expect(screen.queryByText(/hours/)).toBeNull();
  });

  it("falls back to the daily-count copy when the backend sends no message", () => {
    render(
      <RateLimitCard
        data={{
          feature: "chat_messages",
          feature_title: "Chat Messages",
          current_plan: "pro",
          plan_required: null,
          reset_time: null,
          message: null,
        }}
      />,
    );

    expect(screen.getByText(/GAIA plan limit/)).toBeDefined();
  });

  it("names the feature by its title once, never doubling a noun the title already has", () => {
    render(
      <RateLimitCard
        data={{
          feature: "connector_calls",
          feature_title: "Connector Calls",
          current_plan: "free",
          plan_required: null,
          reset_time: null,
          message: null,
        }}
      />,
    );

    expect(screen.getAllByText("Connector Calls").length).toBeGreaterThan(0);
    expect(document.body.textContent).not.toMatch(/Calls calls/i);
    expect(document.body.textContent).toMatch(/your GAIA plan limit/);
  });
});
