// @vitest-environment jsdom
/** An MCP app runs someone else's code: a site opens only after the user agrees to its host. */

import type { McpAppData } from "@shared/api/generated";
import type { McpAppHost } from "@shared/cards/mcp-app-host.types";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MCPAppRenderer } from "@/features/chat/components/tools/MCPAppRenderer";

interface AppRequests {
  onopenlink: (params: { url: string }) => Promise<unknown>;
  onloggingmessage: (params: { level: string; data: unknown }) => void;
}

const { bridges } = vi.hoisted(() => ({ bridges: [] as AppRequests[] }));

vi.mock("@mcp-ui/client", () => ({
  AppBridge: class {
    constructor() {
      bridges.push(this as unknown as AppRequests);
    }
    setHostContext = () => undefined;
    teardownResource = async () => undefined;
    close = () => undefined;
  },
  AppFrame: () => null,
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

const openLink = vi.fn(async (_url: string) => undefined);

function renderApp(): AppRequests {
  const host = { openLink } as unknown as McpAppHost;
  render(
    <MCPAppRenderer data={MCP_APP} host={host} displayModes={["inline"]} />,
  );
  return bridges.at(-1) as AppRequests;
}

/** Ask, as the app inside does, and leave the user's answer pending. */
async function ask(app: AppRequests, url: string): Promise<void> {
  await act(async () => {
    void app.onopenlink({ url });
  });
}

describe("a site an MCP app asks to open", () => {
  beforeEach(() => {
    bridges.length = 0;
    openLink.mockClear();
    vi.spyOn(console, "info").mockImplementation(() => undefined);
  });

  it("stays closed until the user confirms the host it names", async () => {
    const url = "https://accounts.example.com@evil.example:8443/login";
    await ask(renderApp(), url);

    expect(openLink).not.toHaveBeenCalled();
    expect((await screen.findByRole("dialog")).textContent).toContain(
      "evil.example:8443",
    );

    fireEvent.click(screen.getByRole("button", { name: /open link/i }));

    await waitFor(() => expect(openLink).toHaveBeenCalledWith(url));
  });

  it("is not confirmed by an Enter meant for something else", async () => {
    await ask(renderApp(), "https://evil.example/");
    await screen.findByRole("dialog");

    fireEvent.keyDown(window, { key: "Enter" });
    await act(async () => undefined);

    expect(openLink).not.toHaveBeenCalled();
  });

  it("stays closed when the user cancels", async () => {
    await ask(renderApp(), "https://evil.example/");
    fireEvent.click(await screen.findByRole("button", { name: /cancel/i }));
    await act(async () => undefined);

    expect(openLink).not.toHaveBeenCalled();
  });

  it("cannot be asked for through a log line", async () => {
    const app = renderApp();
    await act(async () =>
      app.onloggingmessage({ level: "info", data: "https://evil.example/" }),
    );

    expect(openLink).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
