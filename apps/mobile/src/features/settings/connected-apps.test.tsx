import type { ConnectedAppResponse } from "@gaia/shared/api/generated";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { Alert } from "react-native";
import { beforeEach, expect, it, vi } from "vitest";
import ConnectedAppsRoute from "@/app/settings/connected-apps";
import { useSessionStore } from "@/lib/session";

const api = vi.hoisted(() => ({
  get: vi.fn(),
  patch: vi.fn(),
  delete: vi.fn(),
}));
vi.mock("@/lib/api", async (actual) => ({
  ...(await actual<object>()),
  api,
}));
vi.mock("expo-clipboard", () => ({ setStringAsync: async () => true }));
// The system's sheet: its rows are on screen while it is up.
vi.mock("@/components/card-kit/sheet", () => ({
  Sheet: ({ isOpen, children }: { isOpen: boolean; children: unknown }) =>
    isOpen ? children : null,
}));

const CLAUDE: ConnectedAppResponse = {
  grant_id: "grant_claude",
  app: {
    name: "Claude",
    identity_host: "claude.ai",
    verified: true,
    logo_uri: null,
    redirect_host: "claude.ai",
  },
  access: "read_write",
  connected_at: "2026-12-01T10:00:00Z",
  last_used_at: null,
};

let connected: ConnectedAppResponse[];
let setup: () => Promise<unknown>;

const open = (origin = "https://api.heygaia.io") => {
  useSessionStore.getState().setSession({
    origin,
    token: "gmd_ada",
    user: { id: "ada", email: "ada@example.test", name: "Ada" },
  });
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: 0 } } })}
    >
      <ConnectedAppsRoute />
    </QueryClientProvider>,
  );
};

beforeEach(() => {
  vi.restoreAllMocks();
  connected = [CLAUDE];
  setup = async () => ({ deployment: { mcp_server_url: null } });
  api.get.mockImplementation((path: string) =>
    path.includes("setup") ? setup() : Promise.resolve({ apps: connected }),
  );
  api.delete.mockReset().mockImplementation(async () => {
    connected = [];
  });
  api.patch.mockReset().mockImplementation(async () => {
    connected = [{ ...CLAUDE, access: "read" }];
  });
});

it("cuts an app off only once they say so, and the list says it is gone", async () => {
  const ask = vi.spyOn(Alert, "alert");
  open();
  fireEvent.click(await screen.findByText("Claude"));
  fireEvent.click(screen.getByText("Disconnect"));
  expect(ask).toHaveBeenCalledWith(
    "Disconnect Claude?",
    expect.stringContaining("loses access to your GAIA right away"),
    expect.anything(),
  );
  expect(api.delete).not.toHaveBeenCalled();

  const [, , buttons] = ask.mock.calls[0];
  await act(async () => buttons?.at(-1)?.onPress?.());
  expect(api.delete).toHaveBeenCalledWith(
    "/connected-apps/grants/grant_claude",
  );
  expect(await screen.findByTestId("connected-apps-none")).toBeTruthy();
});

it("takes away an app's right to change things, and offers that once", async () => {
  open();
  fireEvent.click(await screen.findByText("Claude"));
  fireEvent.click(screen.getByText("Make read only"));
  expect(await screen.findByText("Read only")).toBeTruthy();
  expect(api.patch).toHaveBeenCalledWith(
    "/connected-apps/grants/grant_claude",
    { access: "read" },
  );
  fireEvent.click(screen.getByText("Claude"));
  expect(screen.queryByText("Make read only")).toBeNull();
});

it("gives GAIA Cloud's address without asking the server for it", async () => {
  open();
  expect(await screen.findByText("https://api.heygaia.io/mcp")).toBeTruthy();
  expect(api.get).not.toHaveBeenCalledWith("/setup/status");
});

it("gives a self-hosted server's own address, and none when it takes no apps", async () => {
  open("https://gaia.home");
  await screen.findByText("Claude");
  expect(api.get).toHaveBeenCalledWith("/setup/status");
  expect(screen.queryByText("Server address")).toBeNull();

  setup = async () => ({
    deployment: { mcp_server_url: "https://gaia.home/mcp" },
  });
  open("https://gaia.home");
  expect(await screen.findByText("https://gaia.home/mcp")).toBeTruthy();
});

it("says the apps could not be loaded instead of saying there are none", async () => {
  api.get.mockRejectedValue(new Error("offline"));
  open();
  expect(await screen.findByTestId("settings-failed")).toBeTruthy();
  expect(screen.queryByTestId("connected-apps-none")).toBeNull();
});
