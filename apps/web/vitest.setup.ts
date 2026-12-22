import { vi } from "vitest";

// jsdom has neither WebGL nor the player's wasm; GAIA stays the still it starts as.
vi.mock("@/features/mascot/components/MascotCanvas", () => ({
  MascotCanvas: () => null,
}));
vi.mock("@/features/mascot/lib/still", () => ({
  drawStill: async () => "data:image/webp;base64,",
}));

// jsdom has no layout, so it has no ResizeObserver; HeroUI Tabs and cmdk measure
// themselves with one on mount. A test that needs real sizes stubs its own.
if (typeof window !== "undefined" && !("ResizeObserver" in globalThis)) {
  globalThis.ResizeObserver = class {
    observe() {
      // no-op: jsdom has no layout to observe
    }
    unobserve() {
      // no-op: jsdom has no layout to observe
    }
    disconnect() {
      // no-op: jsdom has no layout to observe
    }
  };
}
