"use client";

import { useEffect, useState } from "react";
import { whenIdle } from "@/lib/idle";

const isTestEnv =
  typeof process !== "undefined" && Boolean(process.env?.VITEST);

/**
 * Returns `true` once the browser reaches an idle frame after hydration
 * (immediately in tests or when `immediate` is true), so non-critical chrome
 * queries don't compete with initial route hydration.
 */
export function useIdleReady(immediate = false): boolean {
  const [ready, setReady] = useState(isTestEnv || immediate);

  useEffect(() => {
    if (ready || typeof window === "undefined") return;
    return whenIdle(() => setReady(true), {
      timeoutMs: 400,
      fallbackDelayMs: 300,
    });
  }, [ready]);

  return ready;
}
