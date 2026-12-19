// @vitest-environment jsdom
import type {
  ConnectedAppListResponse,
  ConnectedAppResponse,
} from "@shared/api/generated";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api/typed";
import { ConnectedAppsList } from "./ConnectedAppsList";

vi.mock("@/lib/api/typed", () => ({
  api: { get: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));

const CLAUDE = {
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
} satisfies ConnectedAppResponse;

const CURSOR = {
  ...CLAUDE,
  grant_id: "grant_cursor",
  app: { ...CLAUDE.app, name: "Cursor" },
  access: "read",
} satisfies ConnectedAppResponse;

function renderWith(apps: ConnectedAppResponse[]) {
  vi.mocked(api.get).mockResolvedValue({
    apps,
  } satisfies ConnectedAppListResponse);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ConnectedAppsList />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.mocked(api.get).mockReset();
  vi.mocked(api.patch)
    .mockReset()
    .mockResolvedValue({ ...CLAUDE, access: "read" });
  vi.mocked(api.delete).mockReset().mockResolvedValue(undefined);
});

describe("ConnectedAppsList", () => {
  it("shows each app with its access", async () => {
    renderWith([CLAUDE, CURSOR]);

    expect(await screen.findByText("Read and change")).toBeTruthy();
    expect(screen.getByText("Read only")).toBeTruthy();
    expect(screen.queryByText(/used/)).toBeNull();
  });

  it("says when the app was last active, from its last token refresh", async () => {
    renderWith([{ ...CLAUDE, last_used_at: new Date().toISOString() }]);

    expect(
      await screen.findByText(/Last active less than a minute ago/),
    ).toBeTruthy();
  });

  it("offers read only only to an app that can change things", async () => {
    renderWith([CLAUDE, CURSOR]);

    const buttons = await screen.findAllByRole("button", {
      name: "Make read only",
    });
    fireEvent.click(buttons[0]);

    expect(buttons).toHaveLength(1);
    await waitFor(() =>
      expect(api.patch).toHaveBeenCalledWith(
        "/api/v1/connected-apps/grants/{grant_id}",
        expect.objectContaining({
          path: { grant_id: "grant_claude" },
          body: { access: "read" },
        }),
      ),
    );
  });

  it("disconnects an app only after the person confirms", async () => {
    renderWith([CURSOR]);

    fireEvent.click(await screen.findByRole("button", { name: "Disconnect" }));
    expect(api.delete).not.toHaveBeenCalled();
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(
      await within(dialog).findByRole("button", { name: /^Disconnect/ }),
    );

    await waitFor(() =>
      expect(api.delete).toHaveBeenCalledWith(
        "/api/v1/connected-apps/grants/{grant_id}",
        expect.objectContaining({ path: { grant_id: "grant_cursor" } }),
      ),
    );
  });

  it("reloads the list when a disconnect fails, since the server may have done it", async () => {
    vi.mocked(api.delete).mockRejectedValue(new Error("network"));
    renderWith([CURSOR]);

    fireEvent.click(await screen.findByRole("button", { name: "Disconnect" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(
      await within(dialog).findByRole("button", { name: /^Disconnect/ }),
    );

    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
  });

  it("reloads the list when making an app read only fails", async () => {
    vi.mocked(api.patch).mockRejectedValue(new Error("network"));
    renderWith([CLAUDE]);

    fireEvent.click(
      await screen.findByRole("button", { name: "Make read only" }),
    );

    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
  });

  it("says when no app is connected", async () => {
    renderWith([]);

    expect(await screen.findByText(/No apps connected yet/)).toBeTruthy();
  });
});
