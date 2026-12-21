"use client";

import type { DesktopUpdateState } from "@gaia/shared/desktop-tools";
import { useCallback, useEffect, useRef, useState } from "react";
import { track } from "@/lib/analytics";
import { getElectronAPI } from "@/lib/electron/api";
import { toast } from "@/lib/toast";

const NO_UPDATE: DesktopUpdateState = { readyVersion: null, installing: false };

/** The downloaded desktop update waiting for a restart, and the restart itself. */
export function useDesktopUpdate() {
  const [update, setUpdate] = useState<DesktopUpdateState>(NO_UPDATE);
  const wasInstallingRef = useRef(false);

  useEffect(() => {
    const api = getElectronAPI();
    if (!api?.getUpdateState || !api.onUpdateStateChanged) return;
    let cancelled = false;
    const apply = (state: DesktopUpdateState): void => {
      // installing only drops back to false when the install failed
      if (wasInstallingRef.current && !state.installing) {
        toast.error("Couldn't install the update", {
          description: "Try Restart to update again.",
        });
      }
      wasInstallingRef.current = state.installing;
      setUpdate(state);
    };
    api
      .getUpdateState()
      .then((state) => {
        if (!cancelled) apply(state);
      })
      .catch((error: unknown) => {
        console.error("Failed to read the desktop update state:", error);
      });
    const unsubscribe = api.onUpdateStateChanged(apply);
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
    });
  }, []);

  return { ...update, restart };
}
