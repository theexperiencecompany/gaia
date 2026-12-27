// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { usePublicSiteRefusals } from "@/hooks/api/usePublicSiteRefusals";
import type { ApiErrorHandler } from "@/lib/api/client";
import { useLoginModalStore } from "@/stores/loginModalStore";

const { push, registered } = vi.hoisted(() => ({
  push: vi.fn(),
  registered: { handle: undefined as unknown },
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
vi.mock("@/lib/api/client", () => ({
  isBackgroundRequest: () => false,
  registerApiErrorHandler: (handle: unknown) => {
    registered.handle = handle;
    return () => undefined;
  },
}));

const refuse = (method: string, status: number, code: string) => {
  const error = {
    config: { method },
    response: { status, data: { code, message: "no" } },
  } as unknown as Parameters<ApiErrorHandler>[0];
  (registered.handle as ApiErrorHandler)(error);
  return error.handled === true;
};

describe("usePublicSiteRefusals", () => {
  beforeEach(() => {
    push.mockClear();
    useLoginModalStore.getState().closeModal();
    const client = new QueryClient();
    renderHook(() => usePublicSiteRefusals(), {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    });
  });

  it("shows the plans to someone whose click needs one", () => {
    expect(refuse("post", 402, "subscription_required")).toBe(true);
    expect(push).toHaveBeenCalledWith("/pricing");
  });

  it("asks someone whose session ended to sign in", () => {
    expect(refuse("post", 401, "NOT_AUTHENTICATED")).toBe(true);
    expect(useLoginModalStore.getState().open).toBe(true);
  });

  it("takes someone whose account is being deleted to where they can restore it", () => {
    expect(refuse("post", 403, "ACCOUNT_BEING_DELETED")).toBe(true);
    expect(push).toHaveBeenCalledWith("/c");
  });

  it("stays quiet about what the page read by itself", () => {
    expect(refuse("get", 402, "subscription_required")).toBe(false);
    expect(refuse("get", 401, "NOT_AUTHENTICATED")).toBe(false);
    expect(push).not.toHaveBeenCalled();
    expect(useLoginModalStore.getState().open).toBe(false);
  });
});
