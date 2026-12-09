// @vitest-environment jsdom
/** The desktop update pill, its failed-install toast, and the once-per-version "updated" toast. */

import type { DesktopUpdateState } from "@gaia/shared/desktop-tools";
import { act, render, renderHook, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { toast } = vi.hoisted(() => ({
  toast: { error: vi.fn(), success: vi.fn(), info: vi.fn() },
}));
vi.mock("@/lib/toast", () => ({ toast }));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));

import { DesktopUpdateButton } from "@/components/layout/sidebar/DesktopUpdateButton";
import { useDesktopUpdatedToast } from "@/hooks/useDesktopUpdatedToast";

let pushState: (state: DesktopUpdateState) => void = () => undefined;

function installApi(state: DesktopUpdateState, version = "0.10.0"): void {
  Object.defineProperty(window, "api", {
    configurable: true,
    value: {
      isElectron: true,
      getVersion: vi.fn(async () => version),
      getUpdateState: vi.fn(async () => state),
      onUpdateStateChanged: (cb: (s: DesktopUpdateState) => void) => {
        pushState = cb;
        return () => undefined;
      },
      restartToUpdate: vi.fn(async () => undefined),
    },
  });
}

beforeEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
});

afterEach(() => {
  Reflect.deleteProperty(window, "api");
});

describe("DesktopUpdateButton", () => {
  it("renders nothing until an update is ready", async () => {
    installApi({ readyVersion: null, installing: false });
    render(<DesktopUpdateButton />);
    await act(async () => undefined);
    expect(screen.queryByText("Restart to update")).toBeNull();
  });

  it("shows Restarting while installing, and toasts when the install fails", async () => {
    installApi({ readyVersion: "0.10.0", installing: false });
    render(<DesktopUpdateButton />);
    expect(await screen.findByText("Restart to update")).toBeTruthy();

    act(() => pushState({ readyVersion: "0.10.0", installing: true }));
    expect(screen.getByText("Restarting…")).toBeTruthy();
    expect(toast.error).not.toHaveBeenCalled();

    act(() => pushState({ readyVersion: "0.10.0", installing: false }));
    expect(screen.getByText("Restart to update")).toBeTruthy();
    expect(toast.error).toHaveBeenCalledTimes(1);
  });
});

describe("useDesktopUpdatedToast", () => {
  it("stays quiet on the first launch and toasts once after an update", async () => {
    installApi({ readyVersion: null, installing: false }, "0.9.0");
    renderHook(() => useDesktopUpdatedToast(true));
    await act(async () => undefined);
    expect(toast.success).not.toHaveBeenCalled();

    installApi({ readyVersion: null, installing: false }, "0.10.0");
    renderHook(() => useDesktopUpdatedToast(true));
    await act(async () => undefined);
    expect(toast.success).toHaveBeenCalledWith(
      "GAIA updated to 0.10.0",
      expect.objectContaining({ action: expect.anything() }),
    );

    renderHook(() => useDesktopUpdatedToast(true));
    await act(async () => undefined);
    expect(toast.success).toHaveBeenCalledTimes(1);
  });

  it("offers no What's new action where its modal is not mounted", async () => {
    localStorage.setItem("gaia:last-desktop-version", "0.9.0");
    installApi({ readyVersion: null, installing: false }, "0.10.0");
    renderHook(() => useDesktopUpdatedToast(false));
    await act(async () => undefined);
    expect(toast.success).toHaveBeenCalledWith(
      "GAIA updated to 0.10.0",
      expect.objectContaining({ action: undefined }),
    );
  });
});
