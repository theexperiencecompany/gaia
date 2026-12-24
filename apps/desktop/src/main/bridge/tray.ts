// System-tray control for the device bridge. The tray is the always-on
// surface: it shows whether this Mac is online, lets the user pause/connect the
// tunnel and toggle launch-at-login, opens the main window on demand, and quits
// the app (stopping the tunnel first). It is the only UI in `--hidden` launches.

import type { BridgeStatus } from "@gaia/shared/bridge-core";
import {
  app,
  Menu,
  type MenuItemConstructorOptions,
  nativeImage,
  Tray,
} from "electron";
import { restartToUpdateItems } from "../app-menu";
import { resourcePath } from "../resources";
import { getDesktopSettings, updateDesktopSettings } from "../settings";
import { getUpdateState, onUpdateStateChange } from "../updater";
import { getBridgeHost } from "./host";
import { applyLaunchAtLogin } from "./launch-at-login";

// Held at module scope so the Tray is not garbage-collected (a dropped Tray
// vanishes from the menu bar).
let tray: Tray | null = null;

function trayImage(): Electron.NativeImage {
  const isMac = process.platform === "darwin";
  return nativeImage.createFromPath(
    // macOS colours a "Template" image to suit the menu bar.
    resourcePath(isMac ? "icons/trayTemplate.png" : "icons/24x24.png"),
  );
}

const DEVICE_LABEL =
  process.platform === "darwin" ? "This Mac" : "This computer";

function statusLabel(status: BridgeStatus): string {
  if (!status.paired) return `${DEVICE_LABEL}: not connected`;
  return status.running ? `${DEVICE_LABEL}: online` : `${DEVICE_LABEL}: paused`;
}

/** Where the tray icon is on screen, or null while there is none. */
export function getTrayBounds(): Electron.Rectangle | null {
  return tray && !tray.isDestroyed() ? tray.getBounds() : null;
}

/** Tray actions that need the main window, owned by the app lifecycle. */
export interface TrayActions {
  /** Show the main window. */
  onOpen: () => void;
  /** Show the server form in the main window. */
  onChangeServer: () => void;
}

function serverLabel(selfHostOrigin: string | null): string {
  return selfHostOrigin
    ? `Server: ${new URL(selfHostOrigin).host}`
    : "Server: GAIA Cloud";
}

function buildMenu(status: BridgeStatus, actions: TrayActions): Menu {
  const host = getBridgeHost();
  const { launchAtLogin, selfHostOrigin } = getDesktopSettings();

  const toggleItem: MenuItemConstructorOptions = status.running
    ? { label: "Pause", click: () => void host.stop() }
    : {
        label: "Connect",
        enabled: status.paired,
        click: () =>
          void host
            .start()
            .catch((err) => console.error("[Tray] connect failed:", err)),
      };

  return Menu.buildFromTemplate([
    { label: statusLabel(status), enabled: false },
    { type: "separator" },
    toggleItem,
    { type: "separator" },
    { label: "Open GAIA", click: actions.onOpen },
    ...restartToUpdateItems(getUpdateState()),
    { type: "separator" },
    { label: serverLabel(selfHostOrigin), enabled: false },
    { label: "Change Server…", click: actions.onChangeServer },
    { type: "separator" },
    {
      label: "Launch at login",
      type: "checkbox",
      checked: launchAtLogin,
      click: (item) => {
        updateDesktopSettings({ launchAtLogin: item.checked });
        applyLaunchAtLogin(item.checked);
      },
    },
    { type: "separator" },
    {
      label: "Quit GAIA",
      // Drop the device offline before exiting so the backend sees a clean
      // disconnect rather than a heartbeat timeout.
      click: () => void host.stop().finally(() => app.quit()),
    },
  ]);
}

/**
 * Create the bridge tray and keep its menu/tooltip in sync with the live
 * tunnel status. The tray may be the only surface (e.g. a `--hidden` login
 * launch), so its actions reach the main window through `actions`.
 */
export function createBridgeTray(actions: TrayActions): void {
  if (tray) return;
  const host = getBridgeHost();
  tray = new Tray(trayImage());
  tray.setToolTip("GAIA");

  const render = (status: BridgeStatus): void => {
    if (!tray || tray.isDestroyed()) return;
    tray.setToolTip(`GAIA — ${statusLabel(status)}`);
    tray.setContextMenu(buildMenu(status, actions));
  };

  render(host.status());
  host.onStatusChange(render);
  onUpdateStateChange(() => render(host.status()));
}
