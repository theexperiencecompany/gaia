import { useEffect, useState } from "react";
import { LIVE_FIT_SETTLE_MS } from "../constants";

/**
 * Keeps the live page the size of the element it is shown in, on a phone or tablet.
 * Returns the ref for that element. Its first size is sent at once, so the page opens at
 * it; a turn of the phone settles before it is sent, so the page is laid out once.
 */
export function useFitToScreen(
  fitTo: (width: number, height: number) => void,
  enabled: boolean,
) {
  const [screen, screenRef] = useState<HTMLElement | null>(null);
  useEffect(() => {
    if (!enabled || !screen) return undefined;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let fitted = false;
    const sendSize = () => {
      fitted = true;
      fitTo(screen.clientWidth, screen.clientHeight);
    };
    const observer = new ResizeObserver(() => {
      clearTimeout(timer);
      if (fitted) timer = setTimeout(sendSize, LIVE_FIT_SETTLE_MS);
      else sendSize();
    });
    observer.observe(screen);
    return () => {
      clearTimeout(timer);
      observer.disconnect();
    };
  }, [enabled, screen, fitTo]);
  return screenRef;
}
