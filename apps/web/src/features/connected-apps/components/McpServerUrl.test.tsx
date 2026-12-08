// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { track } from "@/lib/analytics";
import { copyWithFeedback } from "@/lib/clipboard";
import { McpServerUrl } from "./McpServerUrl";

const deployment = vi.hoisted(() => ({
  mcp_server_url: null as string | null,
}));

vi.mock("@/features/settings/hooks/useSetupStatus", () => ({
  useDeployment: () => deployment,
}));

vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));

vi.mock("@/lib/clipboard", () => ({ copyWithFeedback: vi.fn() }));

beforeEach(() => {
  deployment.mcp_server_url = null;
  vi.mocked(track).mockReset();
  vi.mocked(copyWithFeedback).mockReset().mockResolvedValue(true);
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

  it("counts a copy of the URL, with nothing identifying in the event", async () => {
    deployment.mcp_server_url = "https://api.heygaia.io/mcp";
    render(<McpServerUrl />);

    fireEvent.click(screen.getByRole("button", { name: "Copy to clipboard" }));

    await waitFor(() =>
      expect(track).toHaveBeenCalledWith("connected_app:server_url_copied", {}),
    );
    expect(copyWithFeedback).toHaveBeenCalledWith("https://api.heygaia.io/mcp");
  });

  it("does not count a copy that failed", async () => {
    deployment.mcp_server_url = "https://api.heygaia.io/mcp";
    vi.mocked(copyWithFeedback).mockResolvedValue(false);
    render(<McpServerUrl />);

    fireEvent.click(screen.getByRole("button", { name: "Copy to clipboard" }));

    await waitFor(() => expect(copyWithFeedback).toHaveBeenCalled());
    expect(track).not.toHaveBeenCalled();
  });
});
