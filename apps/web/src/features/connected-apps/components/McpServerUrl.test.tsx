// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { McpServerUrl } from "./McpServerUrl";

const deployment = vi.hoisted(() => ({
  mcp_server_url: null as string | null,
}));

vi.mock("@/features/settings/hooks/useSetupStatus", () => ({
  useDeployment: () => deployment,
}));

beforeEach(() => {
  deployment.mcp_server_url = null;
});

describe("McpServerUrl", () => {
  it("shows the URL to add GAIA with, and a way to copy it", () => {
    deployment.mcp_server_url = "https://api.heygaia.io/mcp";

    render(<McpServerUrl />);

    expect(screen.getByText("https://api.heygaia.io/mcp")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Copy to clipboard" }),
    ).toBeTruthy();
  });

  it("shows nothing where the instance serves no MCP endpoint", () => {
    const { container } = render(<McpServerUrl />);

    expect(container.textContent).toBe("");
  });
});
