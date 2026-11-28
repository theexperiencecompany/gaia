// @vitest-environment jsdom
/**
 * The chat connect card shows its own progress and outcome, so a connect from it raises no
 * toast; a connect from anywhere else still does. Fidelity: the API and the toast are stubbed,
 * the hooks run for real.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const REFUSED = "Resend refused this key, so check you copied all of it.";

const harness = vi.hoisted(() => ({
  connect: vi.fn(),
  toast: {
    loading: vi.fn(() => "toast-id"),
    success: vi.fn(),
    error: vi.fn(),
    dismiss: vi.fn(),
  },
}));

vi.mock("@/features/integrations/api/integrationsApi", () => ({
  integrationsApi: {
    connectIntegration: harness.connect,
    getMyIntegrationsSnapshot: vi.fn(async () => ({ integrations: [] })),
    getIntegrationStatuses: vi.fn(async () => ({ statuses: {} })),
  },
}));

vi.mock("@/lib/toast", () => ({
  toast: Object.assign(vi.fn(), harness.toast),
}));

vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));

vi.mock("@/features/auth/hooks/useAuth", () => ({
  useAuth: () => ({ isAuthenticated: true, openLoginModal: vi.fn() }),
}));

const { useInlineIntegrationConnect } = await import(
  "@/features/integrations/hooks/useInlineIntegrationConnect"
);
const { useIntegrations } = await import(
  "@/features/integrations/hooks/useIntegrations"
);

function withQueryClient({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={new QueryClient()}>
      {children}
    </QueryClientProvider>
  );
}

const toastsRaised = () =>
  Object.values(harness.toast).reduce(
    (sum, fn) => sum + fn.mock.calls.length,
    0,
  );

describe("a connect from the chat card", () => {
  beforeEach(() => {
    harness.connect.mockReset();
    for (const fn of Object.values(harness.toast)) fn.mockClear();
  });

  it("shows a refused key in the card and raises no toast", async () => {
    harness.connect.mockRejectedValue(new Error(REFUSED));
    const { result } = renderHook(() => useInlineIntegrationConnect("resend"), {
      wrapper: withQueryClient,
    });

    await act(() =>
      result.current.connect({ connector_fields: { api_key: "re_wrong" } }),
    );

    expect(result.current.phase).toBe("failed");
    expect(result.current.error).toBe(REFUSED);
    expect(toastsRaised()).toBe(0);
  });

  it("shows the account in the card and raises no toast", async () => {
    harness.connect.mockResolvedValue({
      status: "connected",
      name: "Resend",
      accountLabel: "heygaia.io",
      toolsCount: null,
    });
    const { result } = renderHook(() => useInlineIntegrationConnect("resend"), {
      wrapper: withQueryClient,
    });

    await act(() =>
      result.current.connect({ connector_fields: { api_key: "re_right" } }),
    );

    expect(result.current.accountLabel).toBe("heygaia.io");
    expect(toastsRaised()).toBe(0);
  });
});

describe("a connect from outside the chat card", () => {
  it("still says how it went in a toast", async () => {
    harness.connect.mockRejectedValue(new Error(REFUSED));
    const { result } = renderHook(() => useIntegrations(), {
      wrapper: withQueryClient,
    });

    await act(() =>
      result.current.connectIntegration("resend").catch(() => undefined),
    );

    expect(harness.toast.error).toHaveBeenCalledWith(REFUSED, {
      id: "toast-id",
    });
  });
});
