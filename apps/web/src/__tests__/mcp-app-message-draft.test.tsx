// @vitest-environment jsdom
/** An MCP app's ui/message goes into the composer draft; it never sends a user turn itself. */

import type { McpAppData } from "@shared/api/generated";
import type { McpAppHost } from "@shared/cards/mcp-app-host.types";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { McpApp } from "@/components/card-kit/mcp-app";
import { useComposerStore } from "@/stores/composerStore";

const { sendMessage } = vi.hoisted(() => ({ sendMessage: vi.fn() }));

vi.mock("next/dynamic", async () => ({
  default: (
    await vi.importActual<{ default: typeof import("next/dynamic").default }>(
      "next/dist/shared/lib/app-dynamic",
    )
  ).default,
}));

vi.mock("@/features/chat/live/sendMessage", () => ({ sendMessage }));

vi.mock("@/features/chat/components/tools/MCPAppRenderer", () => ({
  MCPAppRenderer: ({ host }: { host: McpAppHost }) => (
    <>
      {["first", "second"].map((text) => (
        <button
          key={text}
          type="button"
          onClick={() => {
            void host.sendMessage(text);
          }}
        >
          {text}
        </button>
      ))}
    </>
  ),
}));

const MCP_APP: McpAppData = {
  tool_call_id: "call_1",
  tool_name: "show_chart",
  server_url: "https://mcp.example.com",
  resource_uri: "ui://chart",
  html_content: "<p>chart</p>",
  csp: null,
  permissions: null,
  tool_result: null,
  tool_arguments: {},
};

describe("MCP app ui/message", () => {
  beforeEach(() => {
    useComposerStore.setState({ inputText: "", pendingPrompt: null });
  });

  it("drafts the text in the composer instead of sending it as the user", async () => {
    render(<McpApp data={MCP_APP} />);

    fireEvent.click(await screen.findByRole("button", { name: "first" }));

    expect(useComposerStore.getState().inputText).toBe("first");
    expect(sendMessage).not.toHaveBeenCalled();
  });

  it("keeps every message drafted while no composer is on screen", async () => {
    render(<McpApp data={MCP_APP} />);

    fireEvent.click(await screen.findByRole("button", { name: "first" }));
    fireEvent.click(screen.getByRole("button", { name: "second" }));

    const draft = useComposerStore.getState().inputText;
    expect(draft).toContain("first");
    expect(draft).toContain("second");
  });
});
