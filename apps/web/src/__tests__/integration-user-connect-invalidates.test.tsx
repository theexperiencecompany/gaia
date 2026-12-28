// @vitest-environment jsdom
/**
 * A connect the user makes refreshes the integration and tool caches from its
 * own success path, so it never depends on the status broadcast's socket being
 * up. Fidelity: the API and the key form are stubbed; each site's success
 * handler runs for real and the helper is observed, not the refetch it starts.
 */
import type {
  MyIntegrationItem,
  SuggestedIntegrationCard,
} from "@shared/api/generated";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
} from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { PublicIntegrationResponse } from "@/features/integrations/types";

const harness = vi.hoisted(() => ({
  invalidateIntegrationCaches: vi.fn(),
  forms: [] as Array<{
    connect: (
      id: string,
      credentials: { connector_fields?: object },
    ) => Promise<unknown>;
    onConnected: (accountLabel: string | null) => void;
    integration: { name: string };
  }>,
}));

vi.mock("@/features/integrations/api/queryKeys", async (importActual) => ({
  ...(await importActual<
    typeof import("@/features/integrations/api/queryKeys")
  >()),
  invalidateIntegrationCaches: harness.invalidateIntegrationCaches,
}));

vi.mock("@/features/integrations/api/integrationsApi", () => ({
  integrationsApi: {
    connectIntegration: vi.fn(async () => ({
      status: "connected",
      name: "DeepWiki",
    })),
    addIntegration: vi.fn(async () => ({
      status: "connected",
      name: "DeepWiki",
    })),
    getMyIntegrationsSnapshot: vi.fn(async () => ({ integrations: [] })),
    getIntegrationStatuses: vi.fn(async () => ({ statuses: {} })),
  },
}));

vi.mock("@/features/integrations/components/BearerTokenModal", () => ({
  BearerTokenModal: (props: (typeof harness.forms)[number]) => {
    harness.forms.push(props);
    return null;
  },
}));

vi.mock("@/lib/toast", () => ({
  toast: Object.assign(vi.fn(), {
    loading: vi.fn(() => "toast-id"),
    success: vi.fn(),
    error: vi.fn(),
    info: vi.fn(),
    dismiss: vi.fn(),
  }),
}));

vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));

vi.mock("@/features/auth/hooks/useAuth", () => ({
  useAuth: () => ({ isAuthenticated: true, openLoginModal: vi.fn() }),
}));

vi.mock("next/navigation", async (importActual) => ({
  ...(await importActual<typeof import("next/navigation")>()),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

const { integrationsApi } = await import(
  "@/features/integrations/api/integrationsApi"
);
const { integrationKeys } = await import(
  "@/features/integrations/api/queryKeys"
);
const { useIntegrations } = await import(
  "@/features/integrations/hooks/useIntegrations"
);
const { useAddIntegration } = await import(
  "@/app/[locale]/(landing)/marketplace/[slug]/useAddIntegration"
);
const { KeyConnectModal } = await import(
  "@/features/integrations/components/KeyConnectModal"
);
const { IntegrationListCard } = await import(
  "@shared/cards/IntegrationListCard"
);

function withQueryClient({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={new QueryClient()}>
      {children}
    </QueryClientProvider>
  );
}

/** An integration that connects with a key, as the list holds it. */
const keyed = {
  id: "resend",
  name: "Resend",
  status: "not_connected",
  connectionState: "disconnected",
  connectMethods: [{ kind: "key", fields: [], tokenUrl: null }],
} as unknown as MyIntegrationItem;

describe("a connect the user makes refreshes the integration caches", () => {
  beforeEach(() => {
    harness.invalidateIntegrationCaches.mockClear();
    vi.mocked(integrationsApi.connectIntegration).mockClear();
    harness.forms.length = 0;
  });

  it("connectIntegration, when the response says connected", async () => {
    const { result } = renderHook(() => useIntegrations(), {
      wrapper: withQueryClient,
    });

    await act(() => result.current.connectIntegration("deepwiki"));

    expect(harness.invalidateIntegrationCaches).toHaveBeenCalledTimes(1);
  });

  it("the marketplace key form's success", () => {
    const { result } = renderHook(
      () =>
        useAddIntegration({
          integrationId: "deepwiki",
          name: "DeepWiki",
          source: "custom",
          connectMethods: [],
        } as unknown as PublicIntegrationResponse),
      { wrapper: withQueryClient },
    );

    act(() => result.current.keyForm.onConnected());

    expect(harness.invalidateIntegrationCaches).toHaveBeenCalledTimes(1);
  });

  it("any Connect button on an integration that takes a key: it opens the form instead of failing", async () => {
    const client = new QueryClient();
    client.setQueryData(integrationKeys.me, {
      integrations: [keyed],
      total: 1,
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    render(<KeyConnectModal />, { wrapper });
    const { result } = renderHook(() => useIntegrations(), { wrapper });
    expect(harness.forms).toEqual([]);

    await act(() => result.current.connectIntegration("resend"));

    expect(integrationsApi.connectIntegration).not.toHaveBeenCalled();
    const form = harness.forms.at(-1);
    expect(form?.integration.name).toBe("Resend");

    await act(() =>
      form?.connect("resend", { connector_fields: { api_key: "re_1" } }),
    );
    expect(integrationsApi.connectIntegration).toHaveBeenCalledTimes(1);
    expect(harness.invalidateIntegrationCaches).toHaveBeenCalledTimes(1);
  });

  it("adding a suggested integration", async () => {
    const suggestion: SuggestedIntegrationCard = {
      id: "deepwiki",
      name: "DeepWiki",
      description: "Docs for any repo",
      category: "developer",
      iconUrl: null,
      authType: null,
      relevanceScore: 1,
      slug: "deepwiki",
    };
    render(<IntegrationListCard suggestedIntegrations={[suggestion]} />, {
      wrapper: withQueryClient,
    });

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Add" }));
    });

    expect(harness.invalidateIntegrationCaches).toHaveBeenCalledTimes(1);
  });
});
