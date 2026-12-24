export const LOOK_AGAIN_AFTER_MS = 60_000;

export interface SelfUpdaterPorts {
  /** Whether the server has a version this phone can run and has not seen fail. */
  check: () => Promise<boolean>;
  fetch: () => Promise<unknown>;
  /** Restart on the downloaded version. */
  reload: () => Promise<void>;
  mayReload: () => boolean;
  /** The version last reloaded for, kept across restarts. */
  lastReload: { read: () => string | null; write: (version: string) => void };
  now: () => number;
  onError: (what: string, error: unknown) => void;
}

/** Keeps the app on its newest version: looks for one, and runs a downloaded one when it may. */
export function createSelfUpdater({
  check,
  fetch,
  reload,
  mayReload,
  lastReload,
  now,
  onError,
}: SelfUpdaterPorts) {
  let isLooking = false;
  let lookedAt = Number.NEGATIVE_INFINITY;
  let reloadedFor = lastReload.read();

  async function look(): Promise<void> {
    if (isLooking || now() - lookedAt < LOOK_AGAIN_AFTER_MS) return;
    isLooking = true;
    lookedAt = now();
    try {
      if (await check()) await fetch();
    } catch (error) {
      onError("could not get the new version", error);
    } finally {
      isLooking = false;
    }
  }

  /**
   * Reload into a downloaded version, once ever for each: one that crashed and was rolled back
   * is offered again at the next start, and reloading for it would go round for good.
   */
  function apply(version: string): void {
    if (reloadedFor === version || !mayReload()) return;
    try {
      lastReload.write(version);
      reloadedFor = version;
    } catch (error) {
      onError("could not remember the new version", error);
      return;
    }
    reload().catch((error: unknown) =>
      onError("could not start the new version", error),
    );
  }

  return { look, apply };
}
