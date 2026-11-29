// @vitest-environment jsdom
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import IntegrationConnectionPrompt from "@/features/chat/components/bubbles/bot/IntegrationConnectionPrompt";

/**
 * A token-required (bearer) MCP server must collect its token INLINE in the chat
 * card and connect from there — never a modal, never a chat message, never the
 * LLM. Submit calls connectIntegration(id, token); on success the card shows
 * "Connected" and the token is cleared. Remove the bearer input / inline connect
 * and these go red.
 */

const connectIntegration = vi.fn();
const invalidateIntegrationCaches = vi.fn();
let integrations: Record<string, unknown>[] = [];
let isPending = false;

vi.mock("@/features/integrations/hooks/useIntegrations", () => ({
  useIntegrations: () => ({
    integrations,
    isPending,
    connectIntegrationWithoutToast: connectIntegration,
  }),
}));

vi.mock("@/features/integrations/api/queryKeys", () => ({
  invalidateIntegrationCaches: () => invalidateIntegrationCaches(),
}));

vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  useQueryClient: () => ({}),
}));

let storedAccounts: Record<string, unknown>[] = [];

vi.mock("@/features/integrations/hooks/useIntegrationAccounts", () => ({
  useIntegrationAccounts: () => ({
    accounts: storedAccounts,
    isLoading: false,
  }),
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
    connectionState: "disconnected",
    source: "custom",
    available: true,
    authType: "bearer",
    requiresAuth: true,
    connectMethods: [
      {
        kind: "key",
        fields: [{ name: "bearer_token", label: "API token", input: "secret" }],
        tokenUrl: null,
      },
    ],
  };
}

function oauthIntegration() {
  return { ...bearerIntegration(), id: "custom-oauth", authType: "oauth" };
}

function renderCard(id: string) {
  return render(
    <IntegrationConnectionPrompt
      integration_connection_required={{
        integration_id: id,
        integration_name: "Custom",
        message: "Connect it",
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
    invalidateIntegrationCaches.mockReset();
    integrations = [];
    isPending = false;
  });

  it("fetches the list again when the card names an integration it does not have yet", () => {
    // A connector the agent defined this turn is newer than the loaded list.
    renderCard("just-defined");

    expect(invalidateIntegrationCaches).toHaveBeenCalledTimes(1);
  });

  it("waits for the first load instead of refetching", () => {
    isPending = true;
    renderCard("just-defined");

    expect(invalidateIntegrationCaches).not.toHaveBeenCalled();
  });

  it("collects the token in-card and connects with (id, token)", async () => {
    connectIntegration.mockResolvedValue({
      status: "connected",
      toolsCount: 2,
    });
    integrations = [bearerIntegration()];
    renderCard("custom-bearer");

    const input = screen.getByPlaceholderText("Paste your API token");
    fireEvent.change(input, { target: { value: "sk-test-123" } });
    fireEvent.click(screen.getByRole("button", { name: /connect/i }));

    await waitFor(() =>
      expect(connectIntegration).toHaveBeenCalledWith("custom-bearer", {
        connector_fields: { bearer_token: "sk-test-123" },
      }),
    );
    // success surfaces inline, no navigation/modal
    await screen.findByText("Connected");
    expect(screen.getByText("2 tools available")).toBeDefined();
  });

  it("shows the error inline and clears the refused token for a new paste", async () => {
    connectIntegration.mockRejectedValueOnce(new Error("bad token"));
    integrations = [bearerIntegration()];
    renderCard("custom-bearer");

    fireEvent.change(screen.getByPlaceholderText("Paste your API token"), {
      target: { value: "wrong" },
    });
    fireEvent.click(screen.getByRole("button", { name: /connect/i }));

    expect(await screen.findByText("bad token")).toBeDefined();
    const input = screen.getByPlaceholderText(
      "Paste your API token",
    ) as HTMLInputElement;
    expect(input.value).toBe("");
    expect(document.activeElement).toBe(input);
    expect(screen.getByRole("button", { name: "Connect" })).toBeDefined();
    expect(screen.queryByRole("button", { name: /retry/i })).toBeNull();
  });

  it("uses the direct/OAuth path (no token input) for a non-bearer server", async () => {
    connectIntegration.mockResolvedValue({ status: "redirecting" });
    integrations = [oauthIntegration()];
    renderCard("custom-oauth");

    expect(screen.queryByPlaceholderText("Paste your API token")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /connect/i }));

    await waitFor(() =>
      expect(connectIntegration).toHaveBeenCalledWith("custom-oauth", {
        account_id: undefined,
      }),
    );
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
        connectionState: "connected",
        source: "platform",
      },
    ];
    render(
      <IntegrationConnectionPrompt
        integration_connection_required={{
          integration_id: "gmail",
          integration_name: "Gmail",
          message: "Add another Gmail account.",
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
    expect(screen.queryByText("Add another Gmail account.")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Add account" }));

    await waitFor(() =>
      expect(connectIntegration).toHaveBeenCalledWith("gmail", {
        account_id: undefined,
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
        connectionState: "connected",
        source: "platform",
      },
    ];
    render(
      <IntegrationConnectionPrompt
        integration_connection_required={{
          integration_id: "gmail",
          integration_name: "Gmail",
          message: "Your Gmail account work@acme.com lost its connection.",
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
        account_id: "ca_work",
      }),
    );
  });
});

function connectorIntegration() {
  return {
    ...bearerIntegration(),
    id: "fly",
    name: "Fly.io",
    description: "Generic description",
    managedBy: "connector",
    connectMethods: [
      {
        kind: "key",
        fields: [{ name: "token", label: "API token", input: "secret" }],
        tokenUrl: "https://fly.io/user/personal_access_tokens",
      },
    ],
    connector: {
      capability: "Deploy and manage your Fly.io apps",
      allowedHosts: ["api.fly.io", "api.machines.dev"],
      methods: [
        {
          kind: "key",
          fields: [{ name: "token", label: "API token", input: "secret" }],
          tokenUrl: "https://fly.io/user/personal_access_tokens",
        },
      ],
    },
  };
}

describe("IntegrationConnectionPrompt — connector key entry", () => {
  beforeEach(() => {
    connectIntegration.mockReset();
    integrations = [connectorIntegration()];
  });

  it("offers Connect, not Retry, on a connector saved but never connected", () => {
    integrations = [
      {
        ...connectorIntegration(),
        status: "created",
        connectionState: "disconnected",
      },
    ];

    renderCard("fly");

    expect(screen.getByRole("button", { name: "Connect" })).toBeDefined();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.queryByText("Connect it")).toBeNull();
    expect(screen.getByText("Not Connected")).toBeDefined();
  });

  it("shows the capability, the hosts the key is sent to, and where to get the key", () => {
    renderCard("fly");

    expect(
      screen.getByText("Deploy and manage your Fly.io apps"),
    ).toBeDefined();
    expect(screen.queryByText("Generic description")).toBeNull();
    expect(
      screen.getByText("Only sent to api.fly.io and api.machines.dev"),
    ).toBeDefined();
    const link = screen.getByRole("link", { name: /get your api token/i });
    expect(link.getAttribute("href")).toBe(
      "https://fly.io/user/personal_access_tokens",
    );
    expect(link.getAttribute("target")).toBe("_blank");
    expect(screen.getByLabelText("API token")).toBeDefined();
  });

  it("lists every host the key goes to on focus, though the shortened line fits", async () => {
    renderCard("fly");

    const hosts = screen.getByRole("button", {
      name: "Only sent to api.fly.io and api.machines.dev",
    });
    act(() => hosts.focus());

    expect((await screen.findByRole("tooltip")).textContent).toBe(
      "Only sent to api.fly.io, api.machines.dev",
    );
  });

  it("names the command a drafted connector runs and what it installs, before the key is pasted", () => {
    const drafted = connectorIntegration();
    integrations = [
      {
        ...drafted,
        connector: {
          ...drafted.connector,
          command: "flyctl ...",
          installs: ["flyctl 0.3.40"],
        },
      },
    ];

    renderCard("fly");

    expect(
      screen.getByText("Installs flyctl 0.3.40 when it runs.", {
        exact: false,
      }),
    ).toBeDefined();
    expect(screen.getByText("flyctl ...")).toBeDefined();
  });

  it("names no command for a connector GAIA ships", () => {
    renderCard("fly");

    expect(screen.queryByText(/^Runs/)).toBeNull();
  });

  it("says Verifying while the key is checked, then who it connected as", async () => {
    const verification = Promise.withResolvers<unknown>();
    connectIntegration.mockReturnValue(verification.promise);
    renderCard("fly");

    fireEvent.change(screen.getByLabelText("API token"), {
      target: { value: "fo1_secret" },
    });
    fireEvent.click(screen.getByRole("button", { name: /connect/i }));

    expect(await screen.findByText("Verifying…")).toBeDefined();
    verification.resolve({
      status: "connected",
      toolsCount: null,
      accountLabel: "ada@fly.io",
    });

    expect(await screen.findByText("Connected as ada@fly.io")).toBeDefined();
    expect(screen.queryByLabelText("API token")).toBeNull();
  });

  it("shows the server's fix in the card and keeps Connect for a new paste", async () => {
    const fix =
      "Fly.io refused this API token. Copy the whole token and check it hasn't expired";
    connectIntegration.mockRejectedValueOnce(new Error(fix));
    renderCard("fly");

    fireEvent.change(screen.getByLabelText("API token"), {
      target: { value: "wrong" },
    });
    fireEvent.click(screen.getByRole("button", { name: /connect/i }));

    expect(await screen.findByText(fix)).toBeDefined();
    expect(screen.getByLabelText("API token")).toBeDefined();
    expect(screen.getByRole("button", { name: "Connect" })).toBeDefined();
  });

  it("still names the connected account after the chat is reloaded", () => {
    integrations = [
      {
        ...connectorIntegration(),
        status: "connected",
        connectionState: "connected",
      },
    ];
    storedAccounts = [{ id: "a1", displayName: "ada@fly.io", isPrimary: true }];

    renderCard("fly");

    expect(screen.getByText("Connected as ada@fly.io")).toBeDefined();
  });
});
