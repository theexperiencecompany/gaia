// @vitest-environment jsdom
/**
 * Connecting a connector from the chat card, one way in at a time: the method chooser, a key
 * of several fields, a file field, and the CLI sign-in in each phase. Fidelity: the API module
 * is stubbed (fixtures are the gallery's); the card, its hooks and React Query run for real.
 */
import type { MyIntegrationItem } from "@shared/api/generated";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CLI_LOGIN_CELLS } from "@/app/[locale]/dev/connectors/cliLoginFixtures";
import {
  AWS_CLI,
  draftedGitlab,
  draftedKubectl,
  GITHUB_CLI,
  RESEND,
} from "@/app/[locale]/dev/connectors/fixtures";
import IntegrationConnectionPrompt from "@/features/chat/components/bubbles/bot/IntegrationConnectionPrompt";
import { integrationKeys } from "@/features/integrations/api/queryKeys";
import { CliLoginFlow } from "@/features/integrations/components/CliLoginFlow";

const api = vi.hoisted(() => ({
  connectIntegration: vi.fn(),
  getMyIntegrations: vi.fn(),
  getIntegrationAccounts: vi.fn(),
  getCliLogin: vi.fn(),
  startCliLogin: vi.fn(),
  submitCliLoginCode: vi.fn(),
  cancelCliLogin: vi.fn(),
}));
const copyWithFeedback = vi.hoisted(() => vi.fn(async () => true));

vi.mock("@/features/integrations/api/integrationsApi", () => ({
  integrationsApi: api,
}));
vi.mock("@/lib/clipboard", () => ({ copyWithFeedback }));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));
vi.mock("@/features/auth/hooks/useAuth", () => ({
  useAuth: () => ({ isAuthenticated: true, openLoginModal: vi.fn() }),
}));

function loginCell(slug: string) {
  const cell = CLI_LOGIN_CELLS.find(({ integration }) =>
    integration.id.endsWith(`--${slug}`),
  );
  if (!cell) throw new Error(`No CLI login fixture ${slug}`);
  return cell;
}

function renderCard(integration: MyIntegrationItem, expired = false) {
  const catalog = { integrations: [integration], total: 1 };
  api.getMyIntegrations.mockResolvedValue(catalog);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  client.setQueryData(integrationKeys.me, catalog);
  return render(
    <QueryClientProvider client={client}>
      <IntegrationConnectionPrompt
        integration_connection_required={{
          integration_id: integration.id,
          integration_name: integration.name,
          message: `Connect ${integration.name}`,
          expired,
          add_account: false,
          connected_accounts: [],
          reconnect_account: null,
        }}
      />
    </QueryClientProvider>,
  );
}

function connectButton(): HTMLButtonElement {
  return screen.getByRole("button", { name: "Connect" }) as HTMLButtonElement;
}

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset();
  copyWithFeedback.mockClear();
  api.getCliLogin.mockResolvedValue(null);
  api.getIntegrationAccounts.mockResolvedValue({ accounts: [] });
});

describe("choosing how to connect", () => {
  it("offers no chooser for a connector with one way in", () => {
    renderCard(RESEND);

    expect(screen.queryByRole("tablist")).toBeNull();
    expect(screen.getByLabelText("Resend API key")).toBeDefined();
  });

  it("offers each way in, the best one open, and switches to the key", async () => {
    renderCard(GITHUB_CLI);

    const signIn = screen.getByRole("tab", { name: "Sign in" });
    expect(signIn.getAttribute("aria-selected")).toBe("true");
    expect(
      screen.getByRole("button", { name: "Sign in with GitHub CLI" }),
    ).toBeDefined();
    expect(screen.queryByLabelText("personal access token")).toBeNull();

    fireEvent.click(screen.getByRole("tab", { name: "Use a key" }));

    expect(await screen.findByLabelText("personal access token")).toBeDefined();
    expect(
      screen
        .getByRole("link", { name: /get your personal access token/i })
        .getAttribute("href"),
    ).toBe("https://github.com/settings/tokens");
  });
});

describe("a key that stopped working", () => {
  it("asks for a new key, not a sign-in", () => {
    renderCard(RESEND, true);

    expect(screen.getByRole("button", { name: "Save new key" })).toBeDefined();
    expect(screen.queryByRole("button", { name: "Reconnect" })).toBeNull();
  });
});

describe("a connector on the user's own host", () => {
  it("names the host the key will also be sent to, as the user types it", () => {
    renderCard(draftedGitlab("owner-1"));

    expect(
      screen.getByText("Only sent to your GitLab host and gitlab.com"),
    ).toBeDefined();

    fireEvent.change(screen.getByLabelText("GitLab host"), {
      target: { value: " gitlab.acme.dev " },
    });

    expect(
      screen.getByText("Only sent to gitlab.acme.dev and gitlab.com"),
    ).toBeDefined();
    expect(screen.queryByText(/your GitLab host/)).toBeNull();
  });

  it("names only the connector's own hosts when the key takes no host", () => {
    renderCard(RESEND);

    expect(screen.getByText("Only sent to api.resend.com")).toBeDefined();
  });
});

describe("a key of several fields", () => {
  const typeAwsKey = (region = "eu-west-1") => {
    fireEvent.change(screen.getByLabelText("Access key ID"), {
      target: { value: "AKIA4EXAMPLE" },
    });
    fireEvent.change(screen.getByLabelText("Secret access key"), {
      target: { value: "wJalr/secret" },
    });
    fireEvent.change(screen.getByLabelText("Default region"), {
      target: { value: region },
    });
  };

  it("connects only once every field is in, sending each by name", async () => {
    api.connectIntegration.mockResolvedValue({
      status: "connected",
      toolsCount: null,
      accountLabel: "acme-prod",
    });
    renderCard(AWS_CLI);

    expect(connectButton().disabled).toBe(true);
    typeAwsKey("");
    expect(connectButton().disabled).toBe(true);
    typeAwsKey();
    fireEvent.click(connectButton());

    await waitFor(() =>
      expect(api.connectIntegration).toHaveBeenCalledWith("aws-cli", {
        connector_fields: {
          access_key_id: "AKIA4EXAMPLE",
          secret_access_key: "wJalr/secret",
          region: "eu-west-1",
        },
      }),
    );
    expect(await screen.findByText("Connected as acme-prod")).toBeDefined();
    expect(screen.queryByLabelText("Access key ID")).toBeNull();
  });

  it("clears the refused secrets, keeps the plain values and refocuses the first key", async () => {
    const refusal = "AWS CLI refused this key, so check you copied all of it.";
    api.connectIntegration.mockRejectedValue(new Error(refusal));
    renderCard(AWS_CLI);

    typeAwsKey();
    fireEvent.click(connectButton());

    expect(await screen.findByText(refusal)).toBeDefined();
    const keyId = screen.getByLabelText("Access key ID") as HTMLInputElement;
    expect(keyId.value).toBe("");
    expect(
      (screen.getByLabelText("Secret access key") as HTMLInputElement).value,
    ).toBe("");
    expect(
      (screen.getByLabelText("Default region") as HTMLInputElement).value,
    ).toBe("eu-west-1");
    await waitFor(() => expect(document.activeElement).toBe(keyId));
  });
});

describe("a file field", () => {
  it("fills the field from an uploaded file and connects with its text", async () => {
    const kubeconfig = "apiVersion: v1\nkind: Config\n";
    api.connectIntegration.mockResolvedValue({
      status: "connected",
      toolsCount: null,
      accountLabel: "acme-prod",
    });
    const kubectl = draftedKubectl(null);
    const { container } = renderCard(kubectl);

    const picker = container.querySelector("input[type=file]");
    if (!picker) throw new Error("The file field has no upload");
    fireEvent.change(picker, {
      target: { files: [new File([kubeconfig], "config")] },
    });

    await waitFor(() =>
      expect(
        (screen.getByLabelText("kubeconfig") as HTMLTextAreaElement).value,
      ).toBe(kubeconfig),
    );
    fireEvent.click(connectButton());
    await waitFor(() =>
      expect(api.connectIntegration).toHaveBeenCalledWith(kubectl.id, {
        connector_fields: { kubeconfig },
      }),
    );
  });
});

describe("a CLI sign-in", () => {
  it("starts from the sign-in button and says what it is starting", async () => {
    const starting = loginCell("starting");
    api.startCliLogin.mockResolvedValue(starting.login);
    renderCard(GITHUB_CLI);

    expect(
      screen.getByText("Signs in through GitHub CLI's own login"),
    ).toBeDefined();
    fireEvent.click(
      screen.getByRole("button", { name: "Sign in with GitHub CLI" }),
    );

    expect(await screen.findByText("Starting the sign-in…")).toBeDefined();
    expect(api.startCliLogin).toHaveBeenCalledWith(GITHUB_CLI.id);
  });

  it("links to the approval page and shows the code to enter there, with a copy", async () => {
    const waiting = loginCell("code");
    api.getCliLogin.mockResolvedValue(waiting.login);
    renderCard(waiting.integration);

    const open = await screen.findByRole("link", {
      name: /open the sign-in page/i,
    });
    expect(open.getAttribute("href")).toBe("https://github.com/login/device");
    expect(open.getAttribute("target")).toBe("_blank");
    expect(screen.getByText("8F2C-41DA")).toBeDefined();
    expect(
      screen.getByText("Enter this code there, then approve."),
    ).toBeDefined();

    fireEvent.click(screen.getByRole("button", { name: "Copy code" }));
    await waitFor(() =>
      expect(copyWithFeedback).toHaveBeenCalledWith("8F2C-41DA"),
    );
  });

  it("types the code the provider shows back into the CLI", async () => {
    const waiting = loginCell("code-back");
    api.getCliLogin.mockResolvedValue(waiting.login);
    api.submitCliLoginCode.mockResolvedValue(waiting.login);
    renderCard(waiting.integration);

    const field = await screen.findByLabelText(
      "Paste the code GitHub CLI shows after you approve",
    );
    expect(
      screen.getByRole("link", { name: /open the sign-in page/i }),
    ).toBeDefined();
    fireEvent.change(field, { target: { value: "4821-7730" } });
    fireEvent.click(screen.getByRole("button", { name: "Submit" }));

    await waitFor(() =>
      expect(api.submitCliLoginCode).toHaveBeenCalledWith(
        waiting.integration.id,
        { sessionId: waiting.login.sessionId, code: "4821-7730" },
      ),
    );
  });

  it("shows why the CLI refused the code and keeps the field", async () => {
    const refused = loginCell("code-refused");
    api.getCliLogin.mockResolvedValue(refused.login);
    renderCard(refused.integration);

    expect(
      await screen.findByText(
        "GitHub CLI didn't take that code. Copy it again from the page.",
      ),
    ).toBeDefined();
    expect(
      screen.getByLabelText(
        "Paste the code GitHub CLI shows after you approve",
      ),
    ).toBeDefined();
  });

  it("follows a live sign-in until it connects, then names the account", async () => {
    const completing = loginCell("completing");
    const connected = loginCell("connected");
    api.getCliLogin
      .mockResolvedValueOnce(completing.login)
      .mockResolvedValue(connected.login);
    renderCard(completing.integration);

    expect(await screen.findByText("Checking the sign-in…")).toBeDefined();
    expect(
      await screen.findByText("Connected as acme-bot", undefined, {
        timeout: 4000,
      }),
    ).toBeDefined();
    expect(screen.getByText("Connected")).toBeDefined();
    expect(screen.queryByRole("tablist")).toBeNull();
  });

  it("tells its owner about a connected sign-in once, however often it is read again", async () => {
    const completing = loginCell("completing");
    const connected = loginCell("connected");
    api.getCliLogin
      .mockResolvedValueOnce(completing.login)
      .mockResolvedValue(connected.login);
    const onSignedIn = vi.fn();
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <CliLoginFlow
          integrationId={completing.integration.id}
          integrationName={completing.integration.name}
          onSignedIn={onSignedIn}
        />
      </QueryClientProvider>,
    );

    expect(
      await screen.findByText("Connected as acme-bot", undefined, {
        timeout: 4000,
      }),
    ).toBeDefined();
    await client.refetchQueries({
      queryKey: integrationKeys.cliLogin(completing.integration.id),
    });
    await client.refetchQueries({
      queryKey: integrationKeys.cliLogin(completing.integration.id),
    });

    expect(onSignedIn).toHaveBeenCalledTimes(1);
    expect(onSignedIn).toHaveBeenCalledWith("acme-bot");
    expect(api.getCliLogin.mock.calls.length).toBeLessThanOrEqual(5);
  });

  it("stays quiet when a visit finds the sign-in already connected", async () => {
    const connected = loginCell("connected");
    api.getCliLogin.mockResolvedValue(connected.login);
    const onSignedIn = vi.fn();
    render(
      <QueryClientProvider client={new QueryClient()}>
        <CliLoginFlow
          integrationId={connected.integration.id}
          integrationName={connected.integration.name}
          onSignedIn={onSignedIn}
        />
      </QueryClientProvider>,
    );

    expect(await screen.findByText("Connected as acme-bot")).toBeDefined();
    expect(onSignedIn).not.toHaveBeenCalled();
  });

  it("offers Try again after the sign-in timed out", async () => {
    const timedOut = loginCell("timed-out");
    api.getCliLogin.mockResolvedValue(timedOut.login);
    api.startCliLogin.mockResolvedValue(loginCell("starting").login);
    renderCard(timedOut.integration);

    expect(
      await screen.findByText("The sign-in timed out before it was approved."),
    ).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));

    await waitFor(() =>
      expect(api.startCliLogin).toHaveBeenCalledWith(timedOut.integration.id),
    );
    expect(await screen.findByText("Starting the sign-in…")).toBeDefined();
  });
});
