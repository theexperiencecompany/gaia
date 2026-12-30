// @vitest-environment jsdom
/**
 * A token-required (bearer) MCP server must collect its token INLINE in the chat card and
 * connect from there: never a modal, never a chat message, never the LLM. Fidelity: only the
 * integrations API module is stubbed; the card, its hooks and React Query run for real.
 */
import type { MyIntegrationItem } from "@shared/api/generated";
import { IntegrationConnectCard } from "@shared/cards/IntegrationConnectCard";
import { CredentialRefusedError } from "@shared/cards/useConnectAttempt";
import type { IntegrationConnectionData } from "@shared/types";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { RESEND } from "@/app/[locale]/dev/connectors/fixtures";
import { integrationKeys } from "@/features/integrations/api/queryKeys";

const api = vi.hoisted(() => ({
  connectIntegration: vi.fn(),
  getMyIntegrations: vi.fn(),
  getIntegrationAccounts: vi.fn(),
  getCliLogin: vi.fn(),
}));

vi.mock("@/features/integrations/api/integrationsApi", () => ({
  integrationsApi: api,
}));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));
vi.mock("@/features/auth/hooks/useAuth", () => ({
  useAuth: () => ({ isAuthenticated: true, openLoginModal: vi.fn() }),
}));

const TOKEN_PLACEHOLDER = "Paste your API token";

const bearer: MyIntegrationItem = {
  ...RESEND,
  id: "custom-bearer",
  name: "TokenMCP",
  description: "Needs a token",
  source: "custom",
  managedBy: "mcp",
  connector: undefined,
  connectMethods: [
    {
      kind: "key",
      fields: [{ name: "bearer_token", label: "API token", input: "secret" }],
      tokenUrl: null,
    },
  ],
};

const oauth: MyIntegrationItem = {
  ...bearer,
  id: "custom-oauth",
  authType: "oauth",
  connectMethods: [],
};

const connectedGmail: MyIntegrationItem = {
  ...oauth,
  id: "gmail",
  name: "Gmail",
  source: "platform",
  status: "connected",
  connectionState: "connected",
};

const fly: MyIntegrationItem = {
  ...RESEND,
  id: "fly",
  name: "Fly.io",
  description: "Generic description",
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
  connectMethods: [
    {
      kind: "key",
      fields: [{ name: "token", label: "API token", input: "secret" }],
      tokenUrl: "https://fly.io/user/personal_access_tokens",
    },
  ],
};

function prompt(
  integration: Pick<MyIntegrationItem, "id">,
  overrides: Partial<IntegrationConnectionData> = {},
): IntegrationConnectionData {
  return {
    integration_id: integration.id,
    integration_name: "Custom",
    expired: false,
    add_account: false,
    connected_accounts: [],
    reconnect_account: null,
    ...overrides,
  };
}

/** Renders the card over a catalog; a null catalog is a first load that never answers. */
function renderCard(
  catalog: MyIntegrationItem[] | null,
  data: IntegrationConnectionData,
) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  if (catalog) {
    const mine = { integrations: catalog, total: catalog.length };
    api.getMyIntegrations.mockResolvedValue(mine);
    client.setQueryData(integrationKeys.me, mine);
  } else {
    api.getMyIntegrations.mockReturnValue(new Promise(() => undefined));
  }
  return render(
    <QueryClientProvider client={client}>
      <IntegrationConnectCard integration_connection_required={data} />
    </QueryClientProvider>,
  );
}

function tokenInput(): HTMLInputElement {
  return screen.getByPlaceholderText(TOKEN_PLACEHOLDER) as HTMLInputElement;
}

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset();
  api.getCliLogin.mockResolvedValue(null);
  api.getIntegrationAccounts.mockResolvedValue({ accounts: [] });
});

describe("IntegrationConnectionPrompt: inline token entry", () => {
  it("fetches the list again when the card names an integration it does not have yet", async () => {
    // A connector the agent defined this turn is newer than the loaded list.
    renderCard([], prompt({ id: "just-defined" }));

    await waitFor(() =>
      expect(api.getMyIntegrations.mock.calls.length).toBeGreaterThan(1),
    );
  });

  it("waits for the first load instead of refetching", async () => {
    renderCard(null, prompt({ id: "just-defined" }));
    await act(async () => undefined);

    expect(api.getMyIntegrations).toHaveBeenCalledTimes(1);
  });

  it("collects the token in-card and connects with (id, token)", async () => {
    api.connectIntegration.mockResolvedValue({
      status: "connected",
      toolsCount: 2,
    });
    renderCard([bearer], prompt(bearer));

    fireEvent.change(await screen.findByPlaceholderText(TOKEN_PLACEHOLDER), {
      target: { value: "sk-test-123" },
    });
    fireEvent.click(screen.getByRole("button", { name: /connect/i }));

    await waitFor(() =>
      expect(api.connectIntegration).toHaveBeenCalledWith("custom-bearer", {
        connector_fields: { bearer_token: "sk-test-123" },
      }),
    );
    await screen.findByText("Connected");
    expect(screen.getByText("2 tools available")).toBeDefined();
  });

  it("shows the error inline and clears the refused token for a new paste", async () => {
    api.connectIntegration.mockRejectedValueOnce(
      new CredentialRefusedError("bad token"),
    );
    renderCard([bearer], prompt(bearer));

    fireEvent.change(await screen.findByPlaceholderText(TOKEN_PLACEHOLDER), {
      target: { value: "wrong" },
    });
    fireEvent.click(screen.getByRole("button", { name: /connect/i }));

    expect(await screen.findByText("bad token")).toBeDefined();
    expect(tokenInput().value).toBe("");
    expect(document.activeElement).toBe(tokenInput());
    expect(screen.getByRole("button", { name: "Connect" })).toBeDefined();
    expect(screen.queryByRole("button", { name: /retry/i })).toBeNull();
  });

  it("keeps what was pasted when GAIA could not check it, so a retry is one click", async () => {
    api.connectIntegration.mockRejectedValueOnce(
      new Error("TokenMCP took too long to answer"),
    );
    renderCard([bearer], prompt(bearer));

    fireEvent.change(await screen.findByPlaceholderText(TOKEN_PLACEHOLDER), {
      target: { value: "sk-right" },
    });
    fireEvent.click(screen.getByRole("button", { name: /connect/i }));

    await screen.findByText("TokenMCP took too long to answer");
    expect(tokenInput().value).toBe("sk-right");
  });

  it("stops looking and says so when the integration is not in the list", async () => {
    renderCard([], prompt({ id: "gone" }, { integration_name: "Gone" }));

    await screen.findByText("Couldn't find it in your integrations.");
    const reads = api.getMyIntegrations.mock.calls.length;
    await act(async () => new Promise((resolve) => setTimeout(resolve, 50)));
    expect(api.getMyIntegrations.mock.calls.length).toBe(reads);
  });

  it("uses the direct/OAuth path (no token input) for a non-bearer server", async () => {
    api.connectIntegration.mockResolvedValue({ status: "redirecting" });
    renderCard([oauth], prompt(oauth));

    expect(screen.queryByPlaceholderText(TOKEN_PLACEHOLDER)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /connect/i }));

    await waitFor(() =>
      expect(api.connectIntegration).toHaveBeenCalledWith("custom-oauth", {
        account_id: undefined,
      }),
    );
  });

  it("is ready again, with no error, once the desktop app has opened the sign-in", async () => {
    api.connectIntegration.mockResolvedValue({ status: "opened" });
    renderCard([oauth], prompt(oauth));

    fireEvent.click(screen.getByRole("button", { name: /connect/i }));

    await waitFor(() => expect(api.connectIntegration).toHaveBeenCalled());
    const button = await screen.findByRole("button", { name: "Connect" });
    expect(button.hasAttribute("disabled")).toBe(false);
    expect(screen.queryByText(/failed/i)).toBeNull();
  });

  it("shows a loading header (from the streamed name) until the catalog resolves", () => {
    renderCard(null, prompt(bearer));

    expect(screen.getByText("Custom")).toBeDefined();
  });
});

describe("IntegrationConnectionPrompt: adding another account", () => {
  it("keeps an Add account button on an integration that is already connected", async () => {
    api.connectIntegration.mockResolvedValue({ status: "redirecting" });
    renderCard(
      [connectedGmail],
      prompt(connectedGmail, {
        integration_name: "Gmail",
        add_account: true,
        connected_accounts: ["Work", "me@gmail.com"],
      }),
    );

    expect(screen.getByText("Already connected")).toBeDefined();
    expect(screen.getByText("Work")).toBeDefined();
    expect(screen.getByText("me@gmail.com")).toBeDefined();
    expect(screen.getByText("Connected")).toBeDefined();
    expect(screen.queryByText("Add another Gmail account.")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Add account" }));

    await waitFor(() =>
      expect(api.connectIntegration).toHaveBeenCalledWith("gmail", {
        account_id: undefined,
      }),
    );
  });

  it("signs the named expired account back in on a connected integration", async () => {
    api.connectIntegration.mockResolvedValue({ status: "redirecting" });
    renderCard(
      [connectedGmail],
      prompt(connectedGmail, {
        integration_name: "Gmail",
        expired: true,
        reconnect_account: { id: "ca_work", name: "work@acme.com" },
      }),
    );

    fireEvent.click(screen.getByRole("button", { name: "Reconnect" }));

    await waitFor(() =>
      expect(api.connectIntegration).toHaveBeenCalledWith("gmail", {
        account_id: "ca_work",
      }),
    );
  });
});

describe("IntegrationConnectionPrompt: connector key entry", () => {
  it("offers Connect, not Retry, on a connector saved but never connected", () => {
    renderCard(
      [{ ...fly, status: "created", connectionState: "disconnected" }],
      prompt(fly),
    );

    expect(screen.getByRole("button", { name: "Connect" })).toBeDefined();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.queryByText("Connect it")).toBeNull();
    expect(screen.getByText("Not Connected")).toBeDefined();
  });

  it("shows the capability, the hosts the key is sent to, and where to get the key", () => {
    renderCard([fly], prompt(fly));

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
    renderCard([fly], prompt(fly));

    const hosts = screen.getByRole("button", {
      name: "Only sent to api.fly.io and api.machines.dev",
    });
    act(() => hosts.focus());

    expect((await screen.findByRole("tooltip")).textContent).toBe(
      "Only sent to api.fly.io, api.machines.dev",
    );
  });

  it("keeps a drafted connector's command and installer out of the card", () => {
    const connector = fly.connector;
    if (!connector) throw new Error("fly fixture has no connector");
    renderCard(
      [
        {
          ...fly,
          connector: {
            ...connector,
            command: "flyctl ...",
            installs: ["flyctl 0.3.40"],
          },
        },
      ],
      prompt(fly),
    );

    expect(screen.queryByText(/flyctl/)).toBeNull();
    expect(screen.queryByText(/Installs/)).toBeNull();
  });

  it("names no command for a connector GAIA ships", () => {
    renderCard([fly], prompt(fly));

    expect(screen.queryByText(/^Runs/)).toBeNull();
  });

  it("says Verifying while the key is checked, then who it connected as", async () => {
    const verification = Promise.withResolvers<unknown>();
    api.connectIntegration.mockReturnValue(verification.promise);
    renderCard([fly], prompt(fly));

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
    api.connectIntegration.mockRejectedValueOnce(new Error(fix));
    renderCard([fly], prompt(fly));

    fireEvent.change(screen.getByLabelText("API token"), {
      target: { value: "wrong" },
    });
    fireEvent.click(screen.getByRole("button", { name: /connect/i }));

    expect(await screen.findByText(fix)).toBeDefined();
    expect(screen.getByLabelText("API token")).toBeDefined();
    expect(screen.getByRole("button", { name: "Connect" })).toBeDefined();
  });

  it("still names the connected account after the chat is reloaded", async () => {
    api.getIntegrationAccounts.mockResolvedValue({
      accounts: [{ id: "a1", displayName: "ada@fly.io", isPrimary: true }],
    });
    renderCard(
      [{ ...fly, status: "connected", connectionState: "connected" }],
      prompt(fly),
    );

    expect(await screen.findByText("Connected as ada@fly.io")).toBeDefined();
  });
});
