import { useCallback, useId, useSyncExternalStore } from "react";

let awake: string | null = null;
const listeners = new Set<() => void>();

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Whether this orb is the last one touched: only that one moves and follows the pointer, and waking one lets the others rest. */
export function useOnlyOneAwake(): [boolean, () => void] {
  const id = useId();
  const isAwake = useSyncExternalStore(
    subscribe,
    () => awake === id,
    () => false,
  );
  const wake = useCallback(() => {
    awake = id;
    for (const listener of listeners) listener();
  }, [id]);
  return [isAwake, wake];
}
