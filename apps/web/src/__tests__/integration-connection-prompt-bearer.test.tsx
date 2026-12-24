// @vitest-environment jsdom

import { IntegrationConnectCard } from "@shared/cards/IntegrationConnectCard";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

/**
 * A token-required (bearer) MCP server must collect its token INLINE in the chat
 * card and connect from there — never a modal, never a chat message, never the
 * LLM. Submit calls connectIntegration(id, token); on success the card shows
 * "Connected" and the token is cleared. Remove the bearer input / inline connect
 * and these go red.
 */

const connectIntegration = vi.fn();
let integrations: Record<string, unknown>[] = [];

vi.mock("@/features/integrations/hooks/useIntegrations", () => ({
  useIntegrations: () => ({ integrations, connectIntegration }),
}));

vi.mock("@shared/cards/CollapsibleList", () => ({
  CollapsibleList: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
}));

vi.mock("@/features/chat/utils/toolIcons", () => ({
  getToolCategoryIcon: () => null,
}));

function bearerIntegration() {
  return {
    id: "custom-bearer",
    name: "TokenMCP",
    description: "Needs a token",
    status: "not_connected",
    source: "custom",
    available: true,
    authType: "bearer",
    requiresAuth: true,
  };
}

function oauthIntegration() {
  return { ...bearerIntegration(), id: "custom-oauth", authType: "oauth" };
}

function renderCard(id: string) {
  return render(
    <IntegrationConnectCard
      integration_connection_required={{
        integration_id: id,
        integration_name: "Custom",
        expired: false,
        add_account: false,
        connected_accounts: [],
        reconnect_account: null,
      }}
    />,
  );
}

describe("IntegrationConnectionPrompt — inline token entry", () => {
  beforeEach(() => {
    connectIntegration.mockReset();
    integrations = [];
  });

  it("collects the token in-card and connects with (id, token)", async () => {
    connectIntegration.mockResolvedValue({
      status: "connected",
      toolsCount: 2,
    });
    integrations = [bearerIntegration()];
    renderCard("custom-bearer");

    const input = screen.getByPlaceholderText("Paste API token");
    fireEvent.change(input, { target: { value: "sk-test-123" } });
    fireEvent.click(screen.getByRole("button", { name: /connect/i }));

    await waitFor(() =>
      expect(connectIntegration).toHaveBeenCalledWith("custom-bearer", {
        bearerToken: "sk-test-123",
        accountId: undefined,
      }),
    );
    // success surfaces inline, no navigation/modal
    await screen.findByText("Connected");
    expect(screen.getByText("2 tools available")).toBeDefined();
  });

  it("shows the error inline and lets the user retry", async () => {
    connectIntegration.mockRejectedValueOnce(new Error("bad token"));
    integrations = [bearerIntegration()];
    renderCard("custom-bearer");

    fireEvent.change(screen.getByPlaceholderText("Paste API token"), {
      target: { value: "wrong" },
    });
    fireEvent.click(screen.getByRole("button", { name: /connect/i }));

    expect(await screen.findByText("bad token")).toBeDefined();
    expect(screen.getByRole("button", { name: /retry/i })).toBeDefined();
  });

  it("uses the direct/OAuth path (no token input) for a non-bearer server", async () => {
    connectIntegration.mockResolvedValue({ status: "redirecting" });
    integrations = [oauthIntegration()];
    renderCard("custom-oauth");

    expect(screen.queryByPlaceholderText("Paste API token")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /connect/i }));

    await waitFor(() =>
      expect(connectIntegration).toHaveBeenCalledWith("custom-oauth", {
        bearerToken: undefined,
        accountId: undefined,
      }),
    );
  });

  it("is ready again, with no error, once the desktop app has opened the sign-in", async () => {
    connectIntegration.mockResolvedValue({ status: "opened" });
    integrations = [oauthIntegration()];
    renderCard("custom-oauth");

    fireEvent.click(screen.getByRole("button", { name: /connect/i }));

    await waitFor(() => expect(connectIntegration).toHaveBeenCalled());
    const button = await screen.findByRole("button", { name: "Connect" });
    expect(button.hasAttribute("disabled")).toBe(false);
    expect(screen.queryByText(/failed/i)).toBeNull();
  });

  it("shows a loading header (from the streamed name) until the catalog resolves", () => {
    integrations = [];
    renderCard("custom-bearer");
    // No catalog entry yet: the header shows the streamed integration_name.
    expect(screen.getByText("Custom")).toBeDefined();
  });
});

describe("IntegrationConnectionPrompt — adding another account", () => {
  beforeEach(() => {
    connectIntegration.mockReset();
    integrations = [];
  });

  it("keeps an Add account button on an integration that is already connected", async () => {
    connectIntegration.mockResolvedValue({ status: "redirecting" });
    integrations = [
      {
        ...oauthIntegration(),
        id: "gmail",
        name: "Gmail",
        status: "connected",
        source: "platform",
      },
    ];
    render(
      <IntegrationConnectCard
        integration_connection_required={{
          integration_id: "gmail",
          integration_name: "Gmail",
          expired: false,
          add_account: true,
          connected_accounts: ["Work", "me@gmail.com"],
          reconnect_account: null,
        }}
      />,
    );

    expect(screen.getByText("Already connected")).toBeDefined();
    expect(screen.getByText("Work")).toBeDefined();
    expect(screen.getByText("me@gmail.com")).toBeDefined();
    expect(screen.getByText("Connected")).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Add account" }));

    await waitFor(() =>
      expect(connectIntegration).toHaveBeenCalledWith("gmail", {
        bearerToken: undefined,
        accountId: undefined,
      }),
    );
  });

  it("signs the named expired account back in on a connected integration", async () => {
    connectIntegration.mockResolvedValue({ status: "redirecting" });
    integrations = [
      {
        ...oauthIntegration(),
        id: "gmail",
        name: "Gmail",
        status: "connected",
        source: "platform",
      },
    ];
    render(
      <IntegrationConnectCard
        integration_connection_required={{
          integration_id: "gmail",
          integration_name: "Gmail",
          expired: true,
          add_account: false,
          connected_accounts: [],
          reconnect_account: { id: "ca_work", name: "work@acme.com" },
        }}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Reconnect" }));

    await waitFor(() =>
      expect(connectIntegration).toHaveBeenCalledWith("gmail", {
        bearerToken: undefined,
        accountId: "ca_work",
      }),
    );
  });
});
