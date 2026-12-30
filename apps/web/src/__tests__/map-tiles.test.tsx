// @vitest-environment jsdom
import { cleanup, render } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, expect, it, vi } from "vitest";

const { seen } = vi.hoisted(() => ({ seen: vi.fn() }));
vi.mock("@/components/ui/map", () => ({
  MapView: (props: Record<string, unknown> & { children?: ReactNode }) => {
    seen(props);
    return null;
  },
  MapMarker: () => null,
  MarkerContent: () => null,
}));

import { MapBlockView } from "@/config/openui/components/MapBlockView";

afterEach(cleanup);

it("draws from a source that needs no key, and leaves its credit on the map", () => {
  render(<MapBlockView lat={51.5} lng={-0.12} />);

  const [{ attributionControl, styles }] = seen.mock.calls[0];
  // MapLibre's own control is what shows the credit; false takes it off.
  expect(attributionControl).toBeUndefined();
  expect(styles).toEqual({
    dark: "https://tiles.openfreemap.org/styles/dark",
    light: "https://tiles.openfreemap.org/styles/positron",
  });
});
