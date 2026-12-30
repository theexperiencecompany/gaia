import { type RefObject, useLayoutEffect } from "react";

let supportsFieldSizing: boolean | null = null;
function hasNativeFieldSizing(): boolean {
  if (supportsFieldSizing !== null) return supportsFieldSizing;
  // jsdom claims CSS.supports("field-sizing", "content") without implementing layout sizing.
  if (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent)) {
    supportsFieldSizing = false;
    return false;
  }
  supportsFieldSizing =
    typeof CSS !== "undefined" &&
    typeof CSS.supports === "function" &&
    CSS.supports("field-sizing", "content");
  return supportsFieldSizing;
}

/**
 * Grow a textarea to fit its content on every value change; CSS max-height caps it and
 * overflow scrolls past that. Uses native `field-sizing: content` when supported so
 * typing causes zero synchronous JS layout reflows, with a scrollHeight fallback elsewhere.
 */
export function useAutosizeTextarea(
  ref: RefObject<HTMLTextAreaElement | null>,
  value: string,
): void {
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (hasNativeFieldSizing()) {
      if (el.style.getPropertyValue("field-sizing") !== "content") {
        el.style.setProperty("field-sizing", "content");
      }
      return;
    }
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight}px`;
  }, [ref, value]);
}
