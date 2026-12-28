import { describe, expect, it } from "vitest";
import type { ToolCallsDataEntryData } from "../../api/generated";
import { deriveToolCallDisplay } from "./tool-call-display";

function entry(
  overrides: Partial<ToolCallsDataEntryData>,
): ToolCallsDataEntryData {
  return {
    tool_name: "call_executor",
    tool_category: "executor",
    message: "Working on it",
    tool_call_id: null,
    icon_url: null,
    inputs: {},
    integration_name: null,
    show_category: true,
    ...overrides,
  };
}

describe("deriveToolCallDisplay", () => {
  it("never shows the raw tool name under a curated label", () => {
    const display = deriveToolCallDisplay(
      entry({
        tool_name: "spawn_subagent",
        message: "Working on part of it",
        show_category: false,
      }),
    );

    expect(display.primaryLabel).toBe("Working on part of it");
    expect(display.hasCategoryText).toBe(false);
    expect(display.secondaryLabel).not.toContain("spawn_subagent");
  });

  it("still names the app a tool belongs to", () => {
    const display = deriveToolCallDisplay(
      entry({
        tool_name: "GMAIL_FETCH_EMAILS",
        tool_category: "gmail",
        message: "Fetch emails",
        integration_name: "Gmail",
      }),
    );

    expect(display.secondaryLabel).toBe("Gmail");
    expect(display.hasCategoryText).toBe(true);
  });

  it("surfaces failure details on non-bash tool calls so the row renders in red", () => {
    const display = deriveToolCallDisplay(
      entry({
        tool_name: "GMAIL_FETCH_MESSAGES",
        tool_category: "gmail",
        message: "Fetch messages",
        integration_name: "Gmail",
        failed: true,
        failure_summary: "AppError: GMAIL API error (403)",
      }),
    );

    expect(display.failure).toEqual({
      exitCode: null,
      summary: "AppError: GMAIL API error (403)",
    });
  });
});
