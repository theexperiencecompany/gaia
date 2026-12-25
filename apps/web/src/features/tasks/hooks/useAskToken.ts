"use client";

import { useEffect, useSyncExternalStore } from "react";

const KEPT_AS = "gaia-ask-link";

const read = () =>
  window.location.hash.slice(1) || sessionStorage.getItem(KEPT_AS);
const onHash = (tell: () => void) => {
  window.addEventListener("hashchange", tell);
  return () => window.removeEventListener("hashchange", tell);
};

/**
 * The token a message's link carries after its #; null when there is none, undefined while the page loads.
 * It moves out of the address at once, so nothing that records addresses ever holds it.
 */
export function useAskToken(): string | null | undefined {
  const token = useSyncExternalStore(onHash, read, () => undefined);
  useEffect(() => {
    if (!token || !window.location.hash) return;
    sessionStorage.setItem(KEPT_AS, token);
    window.history.replaceState(null, "", window.location.pathname);
  }, [token]);
  return token;
}
