import type { ToolCallsDataEntryData } from "@shared/api/generated";
import { describe, expect, it } from "vitest";
import { deriveToolCallDisplay } from "./toolCallDisplay";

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

  it("words a connector call in the past tense once it has its output", () => {
    const running = entry({
      tool_name: "run_connector",
      message: "Running a connector command",
      finished_message: "Ran a connector command",
    });

    expect(deriveToolCallDisplay(running).primaryLabel).toBe(
      "Running a connector command",
    );
    expect(
      deriveToolCallDisplay({ ...running, output: "ok" }).primaryLabel,
    ).toBe("Ran a connector command");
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
});
