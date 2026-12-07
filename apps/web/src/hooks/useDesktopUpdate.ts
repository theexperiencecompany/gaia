"use client";

import { useCallback, useEffect, useState } from "react";
import { track } from "@/lib/analytics";
import { getElectronAPI } from "@/lib/electron/api";
import { toast } from "@/lib/toast";

/** The downloaded desktop update waiting for a restart, and the restart itself. */
export function useDesktopUpdate() {
  const [readyVersion, setReadyVersion] = useState<string | null>(null);

  useEffect(() => {
    const api = getElectronAPI();
    if (!api?.getUpdateState || !api.onUpdateStateChanged) return;
    let cancelled = false;
    api
      .getUpdateState()
      .then((state) => {
        if (!cancelled) setReadyVersion(state.readyVersion);
      })
      .catch((error: unknown) => {
        console.error("Failed to read the desktop update state:", error);
      });
    const unsubscribe = api.onUpdateStateChanged((state) =>
      setReadyVersion(state.readyVersion),
    );
    return () => {
      cancelled = true;
      unsubscribe();
    };
  }, []);

  const restart = useCallback(() => {
    const restartToUpdate = getElectronAPI()?.restartToUpdate;
    if (!restartToUpdate) return;
    // Tracked before the call: on success the app quits before a later capture could send.
    track("desktop_update:restarted", {});
    restartToUpdate().catch((error: unknown) => {
      console.error("Desktop update failed to install:", error);
      toast.error("Couldn't install the update", {
        description: "Quit and reopen GAIA to try again.",
      });
    });
  }, []);

  return { readyVersion, restart };
}
