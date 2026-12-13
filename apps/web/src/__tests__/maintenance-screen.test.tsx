// @vitest-environment jsdom
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MaintenanceScreen } from "@/features/maintenance/components/MaintenanceScreen";
import { useMaintenanceStore } from "@/stores/maintenanceStore";

describe("MaintenanceScreen", () => {
  afterEach(() => {
    useMaintenanceStore.setState({ active: false });
    vi.unstubAllGlobals();
  });

  it("renders nothing until the API reports maintenance", () => {
    const { container } = render(<MaintenanceScreen />);

    expect(container.innerHTML).toBe("");
  });

  it("tells the user GAIA is in maintenance and reloads on Reload", () => {
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    render(<MaintenanceScreen />);

    act(() => useMaintenanceStore.getState().activate());
    fireEvent.click(screen.getByRole("button", { name: "Reload" }));

    expect(screen.getByRole("alert").textContent).toContain(
      "GAIA is in maintenance mode",
    );
    expect(reload).toHaveBeenCalledOnce();
  });
});
