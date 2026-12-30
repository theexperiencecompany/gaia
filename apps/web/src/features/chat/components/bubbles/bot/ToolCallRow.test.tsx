// @vitest-environment jsdom

import type { ToolCallsDataEntryData } from "@shared/api/generated";
import { StepRow } from "@shared/cards/thread/StepRow";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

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
  it("says under the expanded output how long the whole output was", async () => {
    renderRow(call({ output: "sunny", output_original_length: 4_455_615 }));
    expect(screen.queryByText(TRUNCATED_NOTE)).toBeNull();

    fireEvent.click(screen.getByText("Get forecast"));

    expect(await screen.findByText("sunny")).toBeDefined();
    expect(screen.getByText(TRUNCATED_NOTE)).toBeDefined();
  });

  it("says nothing under an output the server kept whole", async () => {
    renderRow(call({ output: "sunny" }));

    fireEvent.click(screen.getByText("Get forecast"));

    expect(await screen.findByText("sunny")).toBeDefined();
    expect(screen.queryByText(/characters long/)).toBeNull();
  });
});

describe("ToolCallRow terminal", () => {
  const terminal = {
    command: "gh pr view 9999",
    stdout: "",
    stderr: "no pull request found",
    exit_code: 1,
    connector_name: "GitHub CLI",
    icon_url: "https://icons.example/github.png",
  };

  it("shows the command and its error output in place, and says in words that it failed", async () => {
    renderRow(call({ output: "{}", terminal }));

    expect(await screen.findByText("$ gh pr view 9999")).toBeDefined();
    expect(screen.getByText("no pull request found")).toBeDefined();
    expect(screen.getByText(/The command failed/)).toBeDefined();
    expect(
      screen.queryByRole("button", { name: "Show the full output" }),
    ).toBeNull();
  });

  it("replaces the raw arguments the model sent, so nothing is left to expand", () => {
    renderRow(
      call({ output: "{}", terminal, inputs: { argv: ["pr", "view"] } }),
    );

    fireEvent.click(screen.getByText("Get forecast"));

    expect(screen.queryByText("Input")).toBeNull();
  });

  it("opens output too long for the row whole, titled with the connector", async () => {
    const stdout = Array.from({ length: 40 }, (_, n) => `repo-${n}`).join("\n");
    renderRow(call({ output: "{}", terminal: { ...terminal, stdout } }));

    fireEvent.click(
      await screen.findByRole("button", { name: "Show the full output" }),
    );

    expect(screen.getByRole("dialog")).toBeDefined();
    expect(screen.getByText("GitHub CLI")).toBeDefined();
  });

  it("wears the connector's icon on an approval's row, whose own icon is another", () => {
    const { container } = renderRow(
      call({
        tool_name: "approve",
        tool_category: "approvals",
        output: "{}",
        terminal,
      }),
    );

    expect(container.querySelector("img")?.getAttribute("src")).toContain(
      "github.png",
    );
  });
});

const bashCall = (
  command: string,
  overrides: Partial<ToolCallsDataEntryData> = {},
): ToolCallsDataEntryData =>
  call({
    tool_name: "bash",
    tool_category: "executor",
    message: "Running npm test",
    finished_message: "Ran npm test",
    program: "npm",
    icon_program: "npm",
    inputs: { command },
    ...overrides,
  });

describe("ToolCallRow bash calls", () => {
  it("names the program that ran, in the tense the call is in", () => {
    const { unmount } = renderRow(bashCall("cd app && npm test"));
    expect(screen.getByText("Running npm test")).toBeDefined();
    unmount();

    renderRow(bashCall("cd app && npm test", { output: "exit_code: 0" }));
    expect(screen.getByText("Ran npm test")).toBeDefined();
  });

  it("shows the method of an HTTP request the server described", () => {
    renderRow(
      bashCall("curl -X POST https://api.x.io/v1/a", {
        message: "api.x.io/v1/a",
        http: { method: "POST", host: "api.x.io", target: "api.x.io/v1/a" },
      }),
    );
    expect(screen.getByText("api.x.io/v1/a")).toBeDefined();
    expect(screen.getByText("POST")).toBeDefined();
  });

  it("keeps the whole command for the title's tooltip", () => {
    renderRow(bashCall("cd app && npm test"));
    expect(screen.getByText("Running npm test")).toBeDefined();
    expect(screen.queryByText("cd app && npm test")).toBeNull();
  });

  it("marks a failed command with its exit code and the error's first line", () => {
    renderRow(
      bashCall("npm test", {
        output:
          "exit_code: 1\n\nstdout:\nrunning\n\nstderr:\nTypeError: x is not a function\n  at y",
        exit_code: 1,
        failed: true,
        failure_summary: "TypeError: x is not a function",
      }),
    );

    const title = screen.getByText("Ran npm test").parentElement;
    expect(title?.className).toContain("text-danger");
    expect(screen.getByText("Failed")).toBeDefined();
    expect(screen.getByText("exit 1")).toBeDefined();
    expect(screen.getByText("TypeError: x is not a function")).toBeDefined();
  });

  it("shows no failure for a command that exited cleanly", () => {
    renderRow(bashCall("ls", { output: "exit_code: 0", exit_code: 0 }));
    expect(screen.queryByText("Failed")).toBeNull();
    expect(
      screen.getByText("Ran npm test").parentElement?.className,
    ).not.toContain("text-danger");
  });

  it("shows a failure that never reached an exit without inventing a code", () => {
    renderRow(
      bashCall("ls", {
        output: "Error: sandbox unavailable (no capacity)",
        failed: true,
        failure_summary: "Error: sandbox unavailable (no capacity)",
      }),
    );
    expect(screen.getByText("Failed")).toBeDefined();
    expect(screen.queryByText(/^exit /)).toBeNull();
    expect(
      screen.getByText("Error: sandbox unavailable (no capacity)"),
    ).toBeDefined();
  });

  it("keeps the full output in the expanded view of a failed command", async () => {
    renderRow(
      bashCall("npm test", {
        output: "exit_code: 1\n\nstderr:\nboom",
        exit_code: 1,
        failed: true,
      }),
    );
    fireEvent.click(screen.getByText("Ran npm test"));
    expect(await screen.findByText(/exit_code: 1/)).toBeDefined();
  });
});
