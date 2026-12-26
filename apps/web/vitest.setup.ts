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

// jsdom has no Web Animations API; HeroUI's Tabs indicator and TextMorph read
// Element.getAnimations to wait out their transitions.
if (typeof Element !== "undefined" && !Element.prototype.getAnimations) {
  Element.prototype.getAnimations = () => [];
}

// Nor can it tell what is on screen or what a visitor's system prefers. Here nothing scrolls into
// view and motion is unwanted, so no GAIA comes to life. A test that needs either stubs its own.
if (typeof window !== "undefined") {
  globalThis.IntersectionObserver ??= class {
    readonly root = null;
    readonly rootMargin = "";
    readonly scrollMargin = "";
    readonly thresholds = [];
    observe() {
      // no-op: nothing is ever on screen
    }
    unobserve() {
      // no-op: nothing is ever on screen
    }
    disconnect() {
      // no-op: nothing is ever on screen
    }
    takeRecords() {
      return [];
    }
  };
  window.matchMedia ??= (query) =>
    Object.assign(new EventTarget(), {
      matches: query.includes("prefers-reduced-motion: reduce"),
      media: query,
      onchange: null,
      addListener: () => undefined,
      removeListener: () => undefined,
    }) as MediaQueryList;
}
