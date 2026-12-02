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

vi.mock("@/stores/loginModalStore", () => ({
  useLoginModalStore: { getState: () => ({ openModal: vi.fn() }) },
}));

import { getSubscriptionRequiredDetail } from "@shared/types/subscription";
import { toast } from "@/lib/toast";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";
import { processAxiosError } from "@/utils/interceptorUtils";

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

    processAxiosError(error, { router: {} as never });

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

    processAxiosError(error, { router: {} as never });

    expect(toast.error).not.toHaveBeenCalled();
  });

  it("does not open the paywall for an unrelated 402-shaped body, and lets it fall through unhandled", () => {
    const error = {
      response: {
        status: 402,
        data: { message: "Payment required" },
      },
    } as unknown as Parameters<typeof processAxiosError>[0];

    processAxiosError(error, { router: {} as never });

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

    processAxiosError(error, { router: {} as never });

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
      { router: { push } as never },
    );

    expect(toast.error).toHaveBeenCalledWith(
      "Reconnect Google Calendar to load your events.",
      expect.objectContaining({ id: "integration-GOOGLECALENDAR" }),
    );
    expect(pressToastAction(push).label).toBe("Reconnect");
    expect(push).toHaveBeenCalledWith("/integrations?connect=googlecalendar");
  });

  it("falls back to the integrations page when the integration is unknown", () => {
    const push = vi.fn();
    processAxiosError(
      forbidden({ code: "INTEGRATION_NOT_CONNECTED", toolkit: "GMAIL" }),
      { router: { push } as never },
    );

    pressToastAction(push);
    expect(push).toHaveBeenCalledWith("/integrations");
  });
});

describe("429 for a plan-gated feature", () => {
  it("names the feature by the title the server sends", async () => {
    const { showFeatureRestrictedToast } = await import(
      "@/components/shared/RateLimitToast"
    );
    const { handleRateLimitError } = await import("@/utils/interceptorUtils");

    handleRateLimitError({
      code: "rate_limit_exceeded",
      feature: "connector_calls",
      feature_title: "Connector Calls",
      plan_required: "pro",
    });

    expect(showFeatureRestrictedToast).toHaveBeenCalledWith(
      "Connector Calls",
      "pro",
    );
  });
});
