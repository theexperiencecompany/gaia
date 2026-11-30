// @vitest-environment jsdom

import type { ToolCallsDataEntryData } from "@shared/api/generated";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { StepRow } from "@/features/chat/components/bubbles/bot/SubagentRow";

vi.mock("@icons", async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  PackageOpenIcon: () => <svg data-testid="integration-fallback-icon" />,
}));

const call = (
  overrides: Partial<ToolCallsDataEntryData> = {},
): ToolCallsDataEntryData => ({
  tool_name: "get_forecast",
  tool_category: "int_weather",
  message: "Get forecast",
  tool_call_id: "call-1",
  icon_url: null,
  inputs: {},
  integration_name: null,
  show_category: true,
  ...overrides,
});

const renderRow = (entry: ToolCallsDataEntryData) =>
  render(
    <StepRow
      call={entry}
      isLast
      pendingApprovalToolCallIds={new Set()}
      approvalOutcomeByToolCallId={new Map()}
    />,
  );

describe("ToolCallRow icon fallback", () => {
  it("shows the generic integration icon for an integration's tool with no logo", () => {
    renderRow(call({ integration_name: "Bundle Weather" }));
    expect(screen.getByTestId("integration-fallback-icon")).toBeDefined();
  });
});

const TRUNCATED_NOTE =
  "Showing the first part only. The full text is 4,455,615 characters long.";

describe("ToolCallRow output the server cut", () => {
  it("says under the expanded output how long the whole output was", () => {
    renderRow(call({ output: "sunny", output_original_length: 4_455_615 }));
    expect(screen.queryByText(TRUNCATED_NOTE)).toBeNull();

    fireEvent.click(screen.getByText("Get forecast"));

    expect(screen.getByText("sunny")).toBeDefined();
    expect(screen.getByText(TRUNCATED_NOTE)).toBeDefined();
  });

  it("says nothing under an output the server kept whole", () => {
    renderRow(call({ output: "sunny" }));

    fireEvent.click(screen.getByText("Get forecast"));

    expect(screen.getByText("sunny")).toBeDefined();
    expect(screen.queryByText(/characters long/)).toBeNull();
  });
});

describe("ToolCallRow terminal", () => {
  const terminal = {
    command: "gh pr view 9999",
    stdout: "",
    stderr: "no pull request found",
    exit_code: 1,
  };

  it("opens the command and its error output, and says in words that it failed", () => {
    renderRow(call({ output: "{}", terminal }));

    fireEvent.click(screen.getByRole("button", { name: "View terminal" }));

    expect(screen.getByText("$ gh pr view 9999")).toBeDefined();
    expect(screen.getByText("no pull request found")).toBeDefined();
    expect(screen.getByText(/The command failed/)).toBeDefined();
    expect(screen.getByText("(Exit 1)")).toBeDefined();
  });

  it("offers no terminal for a call that carries none", () => {
    renderRow(call({ output: "sunny" }));

    expect(screen.queryByRole("button", { name: "View terminal" })).toBeNull();
  });
});
