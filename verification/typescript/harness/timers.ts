/**
 * Timers the model fires: setTimeout only records its callback, and the model's own
 * action runs it, so a backoff or a timeout ends at whatever point of the search the
 * model chooses instead of when the host's clock says. clearTimeout drops the callback,
 * so a cancelled timer keeps nothing of the code that set it in the model's state.
 */

export interface ModelTimer {
  callback: (() => void) | null;
}

export const installTimers = (timers: ModelTimer[]): void => {
  const schedule = (callback: () => void) => {
    timers.push({ callback });
    return timers.length;
  };
  const cancel = (id: number | undefined) => {
    const timer = id === undefined ? undefined : timers[id - 1];
    if (timer) timer.callback = null;
  };
  Reflect.set(globalThis, "setTimeout", schedule);
  Reflect.set(globalThis, "clearTimeout", cancel);
};

/** Run the oldest timer still waiting; false when none waits. */
export const fireNextTimer = (timers: ModelTimer[]): boolean => {
  const timer = timers.find((waiting) => waiting.callback !== null);
  const callback = timer?.callback;
  if (!timer || !callback) return false;
  timer.callback = null;
  callback();
  return true;
};
