"use client";

import { Chip } from "@heroui/react";
import type { DesktopPermissionStatus } from "@shared/desktop-tools";
import { useCallback, useEffect, useState } from "react";
import { chipVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { SettingsRow } from "@/features/settings/components/ui/SettingsRow";
import { getElectronAPI } from "@/lib/electron/api";
import { toast } from "@/lib/toast";

/** Poll interval while the page is visible — grants happen in System Settings. */
const REFRESH_INTERVAL_MS = 2000;

interface PermissionRowConfig {
  // Only the panes that report a status here; Full Disk Access (which has no
  // readable status) is granted from the This Mac card, not this settings page.
  pane: keyof DesktopPermissionStatus;
  label: string;
  description: string;
  /** Whether the OS offers a real prompt (vs Settings-only granting). */
  promptable: boolean;
}

const PERMISSION_ROWS: PermissionRowConfig[] = [
  {
    pane: "microphone",
    label: "Microphone",
    description: 'Needed for the "Hey GAIA" wake word and voice input.',
    promptable: true,
  },
  {
    pane: "screen",
    label: "Screen Recording",
    description:
      "Lets GAIA see your screen when you ask about it. macOS only allows granting this in System Settings.",
    promptable: false,
  },
  {
    pane: "accessibility",
    label: "Accessibility",
    description:
      "Required for upcoming computer-use features (clicking and typing for you).",
    promptable: true,
  },
];

function statusChip(granted: boolean, known: boolean) {
  if (!known) {
    return (
      <Chip size="sm" variant="soft" className="text-xs">
        Unknown
      </Chip>
    );
  }
  return granted ? (
    <Chip
      size="sm"
      variant="soft"
      color="success"
      className={chipVariants({
        tint: "light",
        className: "text-xs text-emerald-400",
      })}
    >
      Granted
    </Chip>
  ) : (
    <Chip
      size="sm"
      variant="soft"
      color="danger"
      className="bg-red-500/15 text-xs text-red-400"
    >
      Not granted
    </Chip>
  );
}

/** Live permission status rows with grant / open-settings actions. */
export function DesktopPermissions() {
  const [status, setStatus] = useState<DesktopPermissionStatus | null>(null);
  const [settingsOpened, setSettingsOpened] = useState(false);

  const refresh = useCallback(async () => {
    const api = getElectronAPI();
    if (!api) return;
    try {
      setStatus(await api.getDesktopPermissions());
    } catch {
      // Transient IPC failure during polling — keep the last known status.
    }
  }, []);

  useEffect(() => {
    refresh();
    // Instant update when the user comes back from System Settings,
    // with polling as a fallback while the page stays visible.
    const onFocus = () => {
      refresh();
    };
    globalThis.addEventListener("focus", onFocus);
    const interval = setInterval(() => {
      if (document.visibilityState === "visible") refresh();
    }, REFRESH_INTERVAL_MS);
    return () => {
      globalThis.removeEventListener("focus", onFocus);
      clearInterval(interval);
    };
  }, [refresh]);

  const handleRequest = async (row: PermissionRowConfig) => {
    const api = getElectronAPI();
    if (!api) return;
    try {
      if (row.promptable) {
        setStatus(await api.requestDesktopPermission(row.pane));
      } else {
        api.openPermissionSettings(row.pane);
        setSettingsOpened(true);
      }
    } catch {
      toast.error("Could not update that permission. Please try again.");
    }
  };

  return (
    <>
      {PERMISSION_ROWS.map((row) => {
        const value = status?.[row.pane];
        const known = value !== undefined && value !== "unknown";
        const granted = value === "granted";
        // macOS only applies a Screen Recording grant to a freshly launched
        // process, so the running app keeps reporting "denied" — offer a
        // restart once the user has been to System Settings.
        const needsRestart =
          row.pane === "screen" && settingsOpened && !granted;
        return (
          <SettingsRow
            key={row.pane}
            label={row.label}
            description={
              needsRestart
                ? "Enabled it in System Settings? Restart GAIA to apply. macOS only applies this permission on launch."
                : row.description
            }
          >
            <div className="flex items-center gap-2">
              {statusChip(granted, known)}
              {!granted && (
                <GaiaButton
                  size="sm"
                  shape="md"
                  variant="default-soft"
                  onPress={() => {
                    void handleRequest(row);
                  }}
                >
                  {row.promptable ? "Allow" : "Open Settings"}
                </GaiaButton>
              )}
              {needsRestart && (
                <GaiaButton
                  variant="accent-soft"
                  size="sm"
                  shape="md"
                  onPress={() => getElectronAPI()?.relaunchDesktopApp()}
                >
                  Restart GAIA
                </GaiaButton>
              )}
            </div>
          </SettingsRow>
        );
      })}
    </>
  );
}
