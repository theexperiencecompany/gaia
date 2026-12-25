// @vitest-environment jsdom
/**
 * "Setting up tools" follows the server's tools_setup for a just-connected MCP:
 * it shows while discovery runs and clears when the server reports it ready or
 * failed, saying so on failure. Fidelity: the real catalog item drives the real
 * isSettingUpTools and the real heading; the websocket push that re-reads it is not run.
 */
import type { ConnectorToolEntry } from "@shared/api/generated";
import type { MyIntegrationItem } from "@shared/types";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ConnectorToolList } from "@/components/layout/sidebar/right-variants/integration-sidebar/ConnectorToolList";
import { IntegrationToolsHeading } from "@/components/layout/sidebar/right-variants/integration-sidebar/IntegrationToolsHeading";
import { integrationKeys } from "@/features/integrations/api/queryKeys";
import { isSettingUpTools } from "@/features/integrations/utils/catalog";
import { makeMyIntegration } from "./fixtures/integration";

const approvals = vi.hoisted(() => ({
  getHilPreferences: vi.fn().mockResolvedValue({ mode: "auto" }),
  setToolOverride: vi.fn(),
}));
vi.mock("@/features/settings/api/approvalsApi", () => ({
  approvalsApi: approvals,
}));

function connectedMcp(
  toolsSetup: MyIntegrationItem["toolsSetup"],
): MyIntegrationItem {
  return makeMyIntegration("posthog", {
    name: "PostHog",
    description: "Analytics",
    category: "analytics",
    managedBy: "mcp",
    status: "connected",
    connectionState: "connected",
    toolsSetup,
  });
}

function renderHeading(toolsSetup: MyIntegrationItem["toolsSetup"]) {
  const integration = connectedMcp(toolsSetup);
  const isSettling = isSettingUpTools(integration);
  return render(
    <IntegrationToolsHeading
      toolCount={0}
      isConnected
      showToolsSkeleton={isSettling}
      isSettling={isSettling}
      setupFailed={integration.toolsSetup === "failed"}
      onOpenPermissions={() => undefined}
    />,
  );
}

describe("the tools setup indicator", () => {
  it("shows while the server's discovery is running", () => {
    renderHeading("running");
    expect(screen.getByText("Setting up tools")).toBeDefined();
  });

  it("clears and says why when the server reports the discovery failed", () => {
    renderHeading("failed");
    expect(screen.queryByText("Setting up tools")).toBeNull();
    expect(
      screen.getByText(/couldn't load this integration's tools/i),
    ).toBeDefined();
  });

  it("clears without an error when the server reports it ready with no tools", () => {
    const { container } = renderHeading("ready");
    expect(container.textContent).toBe("");
  });

  it("does not wait on an integration no connect reported a discovery for", () => {
    expect(isSettingUpTools(connectedMcp(null))).toBe(false);
  });
});

describe("a connector's tool list", () => {
  const tools: ConnectorToolEntry[] = [
    { name: "repo list", group: "runs_freely" },
    { name: "pr create", group: "asks_first" },
    {
      name: "issue close",
      group: "always_allowed",
      approval_key: "connector:gh:issue close",
    },
  ];

  function renderList() {
    const client = new QueryClient();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    render(
      <QueryClientProvider client={client}>
        <ConnectorToolList integrationId="gh" tools={tools} />
      </QueryClientProvider>,
    );
    return invalidate;
  }

  it("groups each command under how GAIA treats it", () => {
    renderList();
    for (const [title, name] of [
      ["Runs without asking", "repo list"],
      ["Asks first", "pr create"],
      ["Always allowed", "issue close"],
    ]) {
      const group = screen.getByRole("region", { name: title });
      expect(within(group).getByText(name)).toBeDefined();
    }
  });

  it("revokes an always-allowed command through the saved approval and refreshes the list", async () => {
    approvals.getHilPreferences.mockResolvedValue({ mode: "auto" });
    approvals.setToolOverride.mockResolvedValue({ mode: "auto" });
    const invalidate = renderList();

    fireEvent.click(
      screen.getByRole("button", {
        name: "Revoke always allowed for issue close",
      }),
    );

    await waitFor(() =>
      expect(approvals.setToolOverride).toHaveBeenCalledWith(
        "connector:gh:issue close",
        null,
      ),
    );
    await waitFor(() =>
      expect(invalidate).toHaveBeenCalledWith({
        queryKey: integrationKeys.tools("gh"),
      }),
    );
  });

  it("offers no revoke on a command that was never always allowed", () => {
    renderList();
    expect(screen.getAllByRole("button")).toHaveLength(1);
  });
});
