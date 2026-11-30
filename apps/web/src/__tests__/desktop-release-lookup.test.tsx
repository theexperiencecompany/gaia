// @vitest-environment jsdom
//
// The real hook and typed client run against a faked axios transport for
// GET /api/v1/desktop/releases/latest, the lookup every download button fires on page load.

import { renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type * as ApiClient from "@/lib/api/client";

const request = vi.fn();
const toastError = vi.fn();

vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof ApiClient>()),
  apiauth: { request: (...args: unknown[]) => request(...args) },
  apiOrigin: "http://localhost:8000",
}));
vi.mock("@/lib/toast", () => ({
  toast: { error: (...args: unknown[]) => toastError(...args) },
}));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));

import { usePlatformDetection } from "@/hooks/ui/usePlatformDetection";

const RELEASE = {
  status: "available",
  tag: "desktop-v1.2.3",
  html_url: "https://github.com/x/releases/desktop-v1.2.3",
  assets: [
    {
      name: "GAIA-arm64.dmg",
      download_url: "https://example.test/GAIA-arm64.dmg",
      size: 42,
    },
  ],
};

const respond = (status: number, data: unknown) =>
  request.mockImplementation(async () => {
    if (status < 400) return { status, data, headers: {} };
    throw Object.assign(new Error(`Request failed with status ${status}`), {
      isAxiosError: true,
      response: {
        status,
        data,
        headers: { "content-type": "application/json" },
      },
    });
  });

const macArm = (downloads: ReturnType<typeof usePlatformDetection>) =>
  downloads.desktopDownloads.mac.find((variant) => variant.arch === "arm64");

describe("desktop release lookup on page load", () => {
  beforeEach(() => {
    request.mockReset();
    toastError.mockReset();
    vi.spyOn(console, "error").mockImplementation(() => undefined);
  });

  it("links the download button straight to the release's binary", async () => {
    respond(200, RELEASE);
    const { result } = renderHook(() => usePlatformDetection());

    await waitFor(() =>
      expect(result.current.isDesktopReleaseLoading).toBe(false),
    );
    expect(macArm(result.current)?.downloadUrl).toBe(
      "https://example.test/GAIA-arm64.dmg",
    );
  });

  it("falls back quietly when no release is available", async () => {
    respond(200, { status: "unavailable", reason: "github_unreachable" });
    const { result } = renderHook(() => usePlatformDetection());

    await waitFor(() =>
      expect(result.current.isDesktopReleaseLoading).toBe(false),
    );
    expect(macArm(result.current)?.downloadUrl).toBeNull();
    expect(toastError).not.toHaveBeenCalled();
  });

  it("never toasts when the lookup itself fails", async () => {
    respond(502, { message: "Server error" });
    const { result } = renderHook(() => usePlatformDetection());

    await waitFor(() =>
      expect(result.current.isDesktopReleaseLoading).toBe(false),
    );
    expect(macArm(result.current)?.downloadUrl).toBeNull();
    expect(toastError).not.toHaveBeenCalled();
  });
});
