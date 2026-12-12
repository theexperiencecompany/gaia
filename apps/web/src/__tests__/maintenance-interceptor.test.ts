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

import { isMaintenanceResponse } from "@/lib/api/errorCodes";
import { toast } from "@/lib/toast";
import { useMaintenanceStore } from "@/stores/maintenanceStore";
import { processAxiosError } from "@/utils/interceptorUtils";

type AxiosFailure = Parameters<typeof processAxiosError>[0];

const failure = (status: number, data: unknown) =>
  ({ response: { status, data } }) as unknown as AxiosFailure;

describe("maintenance 503", () => {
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

    processAxiosError(error, { router: {} as never });

    expect(useMaintenanceStore.getState().active).toBe(true);
    expect(error.handled).toBe(true);
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("leaves a plain 503 to the generic server-error toast", () => {
    const error = failure(503, { message: "Service Unavailable" });

    processAxiosError(error, { router: {} as never });

    expect(useMaintenanceStore.getState().active).toBe(false);
    expect(toast.error).toHaveBeenCalledWith(
      "Server error. Please try again later.",
    );
  });
});
