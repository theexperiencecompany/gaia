"use client";

import { useEffect } from "react";
import { getElectronAPI } from "@/lib/electron/api";
import { toast } from "@/lib/toast";
import { useWhatsNewStore } from "@/stores/whatsNewStore";

const LAST_DESKTOP_VERSION_KEY = "gaia:last-desktop-version";

/**
 * Toast once when the desktop app opens on a newer version than last time.
 * "What's new" is offered only where its modal is mounted (the paid app shell).
 */
export function useDesktopUpdatedToast(canOpenWhatsNew: boolean): void {
  useEffect(() => {
    const api = getElectronAPI();
    if (!api) return;
    api
      .getVersion()
      .then((version) => {
        const previous = localStorage.getItem(LAST_DESKTOP_VERSION_KEY);
        localStorage.setItem(LAST_DESKTOP_VERSION_KEY, version);
        if (!previous || previous === version) return;
        toast.success(`GAIA updated to ${version}`, {
          action: canOpenWhatsNew
            ? {
                label: "What's new",
                onClick: () => useWhatsNewStore.getState().openModal(),
              }
            : undefined,
        });
      })
      .catch((error: unknown) => {
        console.error("Failed to read the desktop app version:", error);
      });
  }, [canOpenWhatsNew]);
}
