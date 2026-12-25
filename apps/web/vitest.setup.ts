import { afterAll } from "vitest";

// Dexie opens a BroadcastChannel on import and never closes it, and an open one keeps the
// finished file's window and every module in it: workers grew past 800 MB.
const openChannels: BroadcastChannel[] = [];
const NativeBroadcastChannel = globalThis.BroadcastChannel;
globalThis.BroadcastChannel = class extends NativeBroadcastChannel {
  constructor(name: string) {
    super(name);
    openChannels.push(this);
  }
};
afterAll(() => {
  for (const channel of openChannels) channel.close();
});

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
