// @vitest-environment jsdom
import type { CapabilityCatalogResponse } from "@shared/api/generated";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Device } from "../types";
import { DevicesManager } from "./DevicesManager";

const mockUseDevices = vi.fn();

vi.mock("../hooks/useDevices", () => ({
  useDevices: () => mockUseDevices(),
}));

vi.mock("../hooks/useDesktopPlatform", () => ({
  useDesktopPlatform: () => null,
  isThisDeviceSupported: () => false,
}));

vi.mock("../hooks/useBridge", () => ({
  useBridge: () => ({
    status: { deviceId: null },
  }),
}));

vi.mock("@icons", async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    ComputerIcon: (props: Record<string, unknown>) => (
      <svg data-testid="computer-icon" {...props} />
    ),
    SmartPhone01Icon: (props: Record<string, unknown>) => (
      <svg data-testid="smartphone-icon" {...props} />
    ),
  };
});

function makeDevice(overrides: Partial<Device> = {}): Device {
  return {
    id: "dev-1",
    name: "Moto Phone",
    platform: "android",
    status: "active",
    daemon_version: "0.1.0",
    online: false,
    last_seen_at: null,
    created_at: "2026-12-02T00:00:00Z",
    servers: [],
    capability_status: null,
    grants: [],
    ...overrides,
  };
}

const OTP_NOTE =
  "Screenshots are not redacted: a screen capture can show a code.";

const CATALOG: CapabilityCatalogResponse = {
  version: 1,
  otp_screenshot_note: OTP_NOTE,
  items: [
    {
      key: "calendar.read",
      category: "tool",
      namespace: "calendar",
      kind: "read",
      works_locked: false,
      backend: "provider",
      setup_hint: "",
      description: "Read upcoming calendar events",
    },
    {
      key: "sms.otp",
      category: "special",
      namespace: "",
      kind: "read",
      works_locked: true,
      backend: "",
      setup_hint: "",
      description: "Show one-time codes from SMS",
    },
  ],
};

function mockHook(overrides: Record<string, unknown> = {}) {
  const hook = {
    devices: [makeDevice()],
    isLoading: false,
    error: null,
    refetch: vi.fn(),
    revokeDevice: vi.fn(),
    revokingId: null,
    catalog: CATALOG,
    grantCapability: vi.fn(),
    revokeCapability: vi.fn(),
    togglingCapability: null,
    ...overrides,
  };
  mockUseDevices.mockReturnValue(hook);
  return hook;
}

function expandCapabilities() {
  fireEvent.click(screen.getByText(/Capabilities & permissions/));
}

describe("DevicesManager", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders smartphone icon and Android offline message without CLI command", () => {
    mockUseDevices.mockReturnValue({
      devices: [makeDevice({ platform: "android", online: false })],
      isLoading: false,
      error: null,
      refetch: vi.fn(),
      revokeDevice: vi.fn(),
      revokingId: null,
      catalog: CATALOG,
      grantCapability: vi.fn(),
      revokeCapability: vi.fn(),
      togglingCapability: null,
    });

    render(<DevicesManager />);

    expect(screen.getByTestId("smartphone-icon")).toBeTruthy();
    expect(screen.queryByTestId("computer-icon")).toBeNull();
    expect(
      screen.getByText(
        "This phone is offline. Open GAIA Bridge on your phone and check that the connection is enabled.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText(/gaia bridge up/)).toBeNull();
  });

  it("renders computer icon and CLI offline instructions for desktop devices", () => {
    mockUseDevices.mockReturnValue({
      devices: [
        makeDevice({
          id: "dev-2",
          name: "Work Mac",
          platform: "darwin",
          online: false,
        }),
      ],
      isLoading: false,
      error: null,
      refetch: vi.fn(),
      revokeDevice: vi.fn(),
      revokingId: null,
      catalog: CATALOG,
      grantCapability: vi.fn(),
      revokeCapability: vi.fn(),
      togglingCapability: null,
    });

    render(<DevicesManager />);

    expect(screen.getByTestId("computer-icon")).toBeTruthy();
    expect(screen.queryByTestId("smartphone-icon")).toBeNull();
    expect(screen.getByText(/gaia bridge up/)).toBeTruthy();
    expect(screen.getByText("Setup guide")).toBeTruthy();
  });

  it("shows when the device was last seen", () => {
    mockHook({
      devices: [makeDevice({ last_seen_at: "2026-12-02T10:30:00Z" })],
    });

    render(<DevicesManager />);

    expect(screen.getByText(/^Last seen .*2026/)).toBeTruthy();
  });

  it("omits last-seen text for a device that never connected", () => {
    mockHook();

    render(<DevicesManager />);

    expect(screen.queryByText(/Last seen/)).toBeNull();
  });

  it("shows the ready count and what each unready capability needs", () => {
    mockHook({
      devices: [
        makeDevice({
          capability_status: {
            "sms.otp": "ready",
            "calendar.read": "ready",
            "contacts.read": "needs_setup:permission_denied",
          },
        }),
      ],
    });

    render(<DevicesManager />);

    expect(screen.getByText("2 ready")).toBeTruthy();
    expect(
      screen.getByText(/contacts read needs permission denied/),
    ).toBeTruthy();
  });

  it("keeps capability toggles hidden until the section is expanded", () => {
    mockHook();

    render(<DevicesManager />);
    expect(screen.queryByLabelText("Grant calendar.read")).toBeNull();

    expandCapabilities();

    expect(screen.getByLabelText("Grant calendar.read")).toBeTruthy();
    expect(screen.getByText("Read upcoming calendar events")).toBeTruthy();
  });

  it("warns that screenshots can expose a code next to the sms.otp grant", () => {
    mockHook();

    render(<DevicesManager />);
    expandCapabilities();

    expect(screen.getByText(OTP_NOTE)).toBeTruthy();
  });

  it("reflects the device's grants in the toggles", () => {
    mockHook({ devices: [makeDevice({ grants: ["calendar.read"] })] });

    render(<DevicesManager />);
    expandCapabilities();

    expect(
      (screen.getByLabelText("Grant calendar.read") as HTMLInputElement)
        .checked,
    ).toBe(true);
    expect(
      (screen.getByLabelText("Grant sms.otp") as HTMLInputElement).checked,
    ).toBe(false);
  });

  it("grants a capability when an off toggle is switched on", () => {
    const hook = mockHook();

    render(<DevicesManager />);
    expandCapabilities();
    fireEvent.click(screen.getByLabelText("Grant sms.otp"));

    expect(hook.grantCapability).toHaveBeenCalledWith("dev-1", "sms.otp");
    expect(hook.revokeCapability).not.toHaveBeenCalled();
  });

  it("revokes a capability when a granted toggle is switched off", () => {
    const hook = mockHook({
      devices: [makeDevice({ grants: ["calendar.read"] })],
    });

    render(<DevicesManager />);
    expandCapabilities();
    fireEvent.click(screen.getByLabelText("Grant calendar.read"));

    expect(hook.revokeCapability).toHaveBeenCalledWith(
      "dev-1",
      "calendar.read",
    );
    expect(hook.grantCapability).not.toHaveBeenCalled();
  });
});
