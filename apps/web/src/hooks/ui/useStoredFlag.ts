"use client";

import { useCallback, useSyncExternalStore } from "react";

const FLAG_SET = "1";

function subscribe(onChange: () => void): () => void {
  window.addEventListener("storage", onChange);
  return () => window.removeEventListener("storage", onChange);
}

/**
 * A boolean remembered in localStorage. It reads as set on the server and
 * before hydration, so UI that only shows while the flag is unset never flashes.
 */
export function useStoredFlag(key: string): [boolean, () => void] {
  const isSet = useSyncExternalStore(
    subscribe,
    () => window.localStorage.getItem(key) === FLAG_SET,
    () => true,
  );
  const set = useCallback(() => {
    window.localStorage.setItem(key, FLAG_SET);
    window.dispatchEvent(new StorageEvent("storage", { key }));
  }, [key]);
  return [isSet, set];
}
