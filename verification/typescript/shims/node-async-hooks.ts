/**
 * node:async_hooks for wide-events.ts alone (loader/register.mjs): an AsyncLocalStorage that
 * never holds a store, so every wideLog call runs as it does outside a boundary.
 *
 * The store only gathers fields for the boundary's one log line (wideLog.set is a no-op
 * without it, and the boundary still emits its line), so no checked behaviour reads it.
 * arrival-order.ts orders messages with AsyncLocalStorage, so it is not mapped here.
 */

export class AsyncLocalStorage<Store> {
  getStore(): Store | undefined {
    return undefined;
  }

  run<Result>(_store: Store, callback: () => Result): Result {
    return callback();
  }
}
