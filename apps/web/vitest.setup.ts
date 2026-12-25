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
