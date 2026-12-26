/** Resolves when the one before has had its turn; `done` lets the next one start, and is safe to call again. */
interface Turn {
  ready: Promise<void>;
  done: () => void;
}

/**
 * Take the next turn to wake. Waking keeps the page busy for a moment, so the GAIAs on a page
 * wake one after the other, in the order they stand on it, and the first is not held up by the rest.
 */
export function createTurns(): () => Turn {
  let last = Promise.resolve();
  return () => {
    const ready = last;
    const { promise, resolve } = Promise.withResolvers<void>();
    last = ready.then(() => promise);
    return { ready, done: resolve };
  };
}
