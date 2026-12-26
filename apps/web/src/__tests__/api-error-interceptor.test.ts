import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/components/shared/RateLimitToast", () => ({
  showFeatureRestrictedToast: vi.fn(),
  showRateLimitToast: vi.fn(),
  showTokenLimitToast: vi.fn(),
}));

vi.mock("@/lib/toast", () => ({
  toast: {
    error: vi.fn(),
    info: vi.fn(),
    success: vi.fn(),
    warning: vi.fn(),
  },
}));

vi.mock("@/stores/loginModalStore", () => {
  const openModal = vi.fn();
  return { useLoginModalStore: { getState: () => ({ openModal }) } };
});

import { getSubscriptionRequiredDetail } from "@shared/types/subscription";
import { AxiosHeaders } from "axios";
import { requestOriginHeaders } from "@/lib/api/client";
import { isMaintenanceResponse } from "@/lib/api/errorCodes";
import { toast } from "@/lib/toast";
import { useLoginModalStore } from "@/stores/loginModalStore";
import { useMaintenanceStore } from "@/stores/maintenanceStore";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";
import { processAxiosError } from "@/utils/interceptorUtils";

const onAccountLocked = vi.fn();

describe("402 subscription_required handling", () => {
  beforeEach(() => {
    useUpgradeModalStore.setState({ open: false, offer: null });
    vi.clearAllMocks();
  });

  it("extracts the subscription_required envelope from a 402 body", () => {
    const detail = getSubscriptionRequiredDetail({
      code: "subscription_required",
      message: "Subscribe to keep chatting",
      checkout_url: "https://checkout.example/session",
      discount_code: "LAUNCH20",
    });

    expect(detail).toEqual({
      code: "subscription_required",
      message: "Subscribe to keep chatting",
      checkout_url: "https://checkout.example/session",
      discount_code: "LAUNCH20",
    });
  });

  it("returns undefined for a body that isn't the subscription_required shape", () => {
    expect(
      getSubscriptionRequiredDetail({ message: "Not found" }),
    ).toBeUndefined();
    expect(
      getSubscriptionRequiredDetail({ code: "other_code", message: "no" }),
    ).toBeUndefined();
  });

  it("opens the paywall modal with the 402 payload and marks the error handled", () => {
    const error = {
      response: {
        status: 402,
        data: {
          code: "subscription_required",
          message: "Subscribe to keep chatting",
          checkout_url: "https://checkout.example/session",
          discount_code: "LAUNCH20",
        },
      },
    } as unknown as Parameters<typeof processAxiosError>[0];

    processAxiosError(error, { router: {} as never, onAccountLocked });

    const state = useUpgradeModalStore.getState();
    expect(state.open).toBe(true);
    // No checkout link rides on the offer: the wall mints its own session
    // when the user actually asks to subscribe.
    expect(state.offer).toEqual({
      discountCode: "LAUNCH20",
      message: "Subscribe to keep chatting",
    });
    expect(error.handled).toBe(true);
  });

  it("suppresses the generic error toast for a 402 subscription_required response", () => {
    const error = {
      response: {
        status: 402,
        data: {
          code: "subscription_required",
          message: "Subscribe to keep chatting",
          checkout_url: null,
          discount_code: null,
        },
      },
    } as unknown as Parameters<typeof processAxiosError>[0];

    processAxiosError(error, { router: {} as never, onAccountLocked });

    expect(toast.error).not.toHaveBeenCalled();
  });

  it("does not open the paywall for an unrelated 402-shaped body, and lets it fall through unhandled", () => {
    const error = {
      response: {
        status: 402,
        data: { message: "Payment required" },
      },
    } as unknown as Parameters<typeof processAxiosError>[0];

    processAxiosError(error, { router: {} as never, onAccountLocked });

    expect(useUpgradeModalStore.getState().open).toBe(false);
    // Not marking `handled` lets the caller's (service.ts) default error
    // handling show a toast instead of the request vanishing silently.
    expect(error.handled).toBe(false);
  });

  it("does not mark a malformed 402 body (no envelope at all) as handled", () => {
    const error = {
      response: {
        status: 402,
        data: {},
      },
    } as unknown as Parameters<typeof processAxiosError>[0];

    processAxiosError(error, { router: {} as never, onAccountLocked });

    expect(useUpgradeModalStore.getState().open).toBe(false);
    expect(error.handled).toBe(false);
  });
});

interface ToastAction {
  label: string;
  onClick: () => void;
}

function forbidden(data: Record<string, unknown>) {
  return {
    response: { status: 403, data },
  } as unknown as Parameters<typeof processAxiosError>[0];
}

function pressToastAction(push: ReturnType<typeof vi.fn>): ToastAction {
  const options = vi.mocked(toast.error).mock.calls[0]?.[1] as {
    action: ToastAction;
  };
  options.action.onClick();
  expect(push).toHaveBeenCalledTimes(1);
  return options.action;
}

describe("403 ACCOUNT_BEING_DELETED", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it.each([undefined, true])(
    "locks the app without a toast, whoever asked (background: %s)",
    (background) => {
      const error = {
        ...forbidden({ code: "ACCOUNT_BEING_DELETED", message: "Locked" }),
        config: { headers: new AxiosHeaders(requestOriginHeaders(background)) },
      } as unknown as Parameters<typeof processAxiosError>[0];

      processAxiosError(error, { router: {} as never, onAccountLocked });

      expect(onAccountLocked).toHaveBeenCalledTimes(1);
      expect(toast.error).not.toHaveBeenCalled();
      expect(error.handled).toBe(true);
    },
  );
});

describe("403 INTEGRATION_NOT_CONNECTED toast", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  // Regression: the calendar 403 toast's Reconnect only opened /integrations,
  // leaving the user to find Google Calendar and connect it themselves.
  it("starts that integration's connect flow when Reconnect is pressed", () => {
    const push = vi.fn();
    processAxiosError(
      forbidden({
        code: "INTEGRATION_NOT_CONNECTED",
        toolkit: "GOOGLECALENDAR",
        integration_id: "googlecalendar",
        message: "Reconnect Google Calendar to load your events.",
      }),
      { router: { push } as never, onAccountLocked },
    );

    expect(toast.error).toHaveBeenCalledWith(
      "Reconnect Google Calendar to load your events.",
      expect.objectContaining({ id: "integration-GOOGLECALENDAR" }),
    );
    expect(pressToastAction(push).label).toBe("Reconnect");
    expect(push).toHaveBeenCalledWith("/integrations?connect=googlecalendar");
  });

  it("decodes a binary 401 body so the login modal still opens", () => {
    const body = new TextEncoder().encode(
      JSON.stringify({
        code: "NOT_AUTHENTICATED",
        message: "Sign in required",
      }),
    );
    const error = {
      response: { status: 401, data: body.buffer },
    } as unknown as Parameters<typeof processAxiosError>[0];

    processAxiosError(error, { router: {} as never, onAccountLocked });

    expect(useLoginModalStore.getState().openModal).toHaveBeenCalled();
  });

  it("falls back to the integrations page when the integration is unknown", () => {
    const push = vi.fn();
    processAxiosError(
      forbidden({ code: "INTEGRATION_NOT_CONNECTED", toolkit: "GMAIL" }),
      { router: { push } as never, onAccountLocked },
    );

    pressToastAction(push);
    expect(push).toHaveBeenCalledWith("/integrations");
  });
});

describe("maintenance 503", () => {
  const failure = (status: number, data: unknown) =>
    ({ response: { status, data } }) as unknown as Parameters<
      typeof processAxiosError
    >[0];

  beforeEach(() => {
    useMaintenanceStore.setState({ active: false });
    vi.clearAllMocks();
  });

  it("recognises 503 with the MAINTENANCE code only", () => {
    expect(isMaintenanceResponse(503, "MAINTENANCE")).toBe(true);
    expect(isMaintenanceResponse(503, undefined)).toBe(false);
    expect(isMaintenanceResponse(503, "entitlement_unavailable")).toBe(false);
    expect(isMaintenanceResponse(500, "MAINTENANCE")).toBe(false);
  });

  it("raises the maintenance screen and marks the error handled", () => {
    const error = failure(503, {
      code: "MAINTENANCE",
      message: "GAIA is being upgraded. It will be back in a few minutes.",
    });

    processAxiosError(error, { router: {} as never, onAccountLocked });

    expect(useMaintenanceStore.getState().active).toBe(true);
    expect(error.handled).toBe(true);
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("leaves a plain 503 to the generic server-error toast", () => {
    const error = failure(503, { message: "Service Unavailable" });

    processAxiosError(error, { router: {} as never, onAccountLocked });

    expect(useMaintenanceStore.getState().active).toBe(false);
    expect(toast.error).toHaveBeenCalledWith(
      "Server error. Please try again later.",
    );
  });
});

describe("a refused request", () => {
  beforeEach(() => vi.clearAllMocks());

  const refusal = (status: number, background: boolean) =>
    ({
      config: { headers: new AxiosHeaders(requestOriginHeaders(background)) },
      response: {
        status,
        data: { message: "Not authorized for this session" },
      },
    }) as unknown as Parameters<typeof processAxiosError>[0];

  // Opening a chat whose browser run was long over asked for its live view, and toasted the refusal.
  it.each([403, 429, 500])("stays quiet on a %i nobody asked for", (status) => {
    const error = refusal(status, true);
    processAxiosError(error, { router: {} as never, onAccountLocked });
    expect(toast.error).not.toHaveBeenCalled();
    expect(error.handled).toBe(true);
  });

  it.each([403, 500])("says so on a %i the user caused", (status) => {
    processAxiosError(refusal(status, false), {
      router: {} as never,
      onAccountLocked,
    });
    expect(toast.error).toHaveBeenCalledOnce();
  });
});
