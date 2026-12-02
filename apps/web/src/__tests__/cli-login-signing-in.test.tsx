// @vitest-environment jsdom
/**
 * The card's status chip reads the CLI sign-in the flow already holds. Reading it must never
 * leave a refetch of that sign-in without the flow's fetcher. Fidelity: only the integrations
 * API module is stubbed; both hooks and React Query run for real.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { CLI_LOGIN_CELLS } from "@/app/[locale]/dev/connectors/cliLoginFixtures";
import {
  integrationKeys,
  invalidateIntegrationCaches,
} from "@/features/integrations/api/queryKeys";
import {
  useCliLogin,
  useIsSigningIn,
} from "@/features/integrations/hooks/useCliLogin";

const api = vi.hoisted(() => ({ getCliLogin: vi.fn() }));

vi.mock("@/features/integrations/api/integrationsApi", () => ({
  integrationsApi: api,
}));

const ID = "vercel";
const STARTING = CLI_LOGIN_CELLS[0].login;

function setup() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
  return { queryClient, wrapper };
}

describe("useIsSigningIn", () => {
  let consoleError: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    api.getCliLogin.mockReset();
    consoleError = vi
      .spyOn(console, "error")
      .mockImplementation(() => undefined);
  });
  afterEach(() => consoleError.mockRestore());

  it("keeps the flow's fetcher when the integration caches refetch beside the chip", async () => {
    api.getCliLogin.mockResolvedValue(null);
    const { queryClient, wrapper } = setup();
    // The flow mounts first and the chip after it, as in the chat card.
    const { result } = renderHook(
      () => {
        useCliLogin(ID, () => undefined);
        return useIsSigningIn(ID);
      },
      { wrapper },
    );
    await waitFor(() => expect(api.getCliLogin).toHaveBeenCalledTimes(1));

    act(() => invalidateIntegrationCaches(queryClient));

    await waitFor(() => expect(api.getCliLogin).toHaveBeenCalledTimes(2));
    expect(
      queryClient.getQueryState(integrationKeys.cliLogin(ID))?.status,
    ).toBe("success");
    expect(consoleError).not.toHaveBeenCalled();
    expect(result.current).toBe(false);
  });

  it("follows a live sign-in the flow caches, without fetching on its own", async () => {
    const { queryClient, wrapper } = setup();
    const { result } = renderHook(() => useIsSigningIn(ID), { wrapper });
    expect(result.current).toBe(false);

    act(() => queryClient.setQueryData(integrationKeys.cliLogin(ID), STARTING));

    await waitFor(() => expect(result.current).toBe(true));
    expect(api.getCliLogin).not.toHaveBeenCalled();
  });
});
