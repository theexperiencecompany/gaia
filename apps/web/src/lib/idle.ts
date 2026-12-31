/** Run callback once the browser is idle; returns a cleanup that cancels the pending call. */
export function whenIdle(
  callback: () => unknown,
  {
    timeoutMs,
    fallbackDelayMs,
  }: { timeoutMs: number; fallbackDelayMs: number },
): () => void {
  if ("requestIdleCallback" in window) {
    const id = requestIdleCallback(callback, { timeout: timeoutMs });
    return () => {
      if (typeof cancelIdleCallback === "function") cancelIdleCallback(id);
    };
  }
  const timer = globalThis.setTimeout(callback, fallbackDelayMs);
  return () => globalThis.clearTimeout(timer);
}
