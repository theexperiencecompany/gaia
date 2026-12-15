/**
 * IPC Handler Registration Module
 *
 * Registers all `ipcMain` handlers that the renderer (via the
 * preload script) can invoke. Keeps IPC surface area in one
 * place for easy auditing.
 *
 * @module ipc
 */

import type {
  DesktopPermissionPane,
  DesktopSettingsSnapshot,
  DesktopToolRequest,
  ProtectedFolder,
} from "@gaia/shared/desktop-tools";
import {
  app,
  type IpcMainEvent,
  type IpcMainInvokeEvent,
  ipcMain,
  shell,
} from "electron";
import { IPC } from "../ipc-channels";
import { listAppIcons, setAppIcon } from "./app-icon";
import { registerBridgeIpcHandlers } from "./bridge/ipc";
import { isTrustedIpcSender } from "./ipc-trust";
import { updatePopupShortcut } from "./popup-shortcut";
import { getCloudOrigin } from "./server-config";
import { connectSelfHostServer, switchToGaiaCloud } from "./server-switch";
import { getDesktopSettings } from "./settings";
import { dispatchDesktopTool } from "./tools";
import {
  getPermissionStatus,
  openPermissionSettings,
  requestFolderAccess,
  requestPermission,
} from "./tools/permissions";
import {
  dismissAssistantPopup,
  resizeAssistantPopup,
  showAssistantPopup,
} from "./windows/assistant-popup";
import { getMainWindow } from "./windows/main";
import { setWakeWordEnabled } from "./windows/wake-listener";

function isCloudAppSender(event: IpcMainEvent | IpcMainInvokeEvent): boolean {
  return event.senderFrame?.origin === getCloudOrigin();
}

/**
 * Register all main-process IPC handlers: platform/version info, the renderer's
 * `window-ready` signal, opening external URLs, wake-word popup show/dismiss,
 * and the desktop-tool bridge (execute, permissions, permission-settings deep link).
 */
export function registerIpcHandlers(onWindowReady: () => void): void {
  const refuse = (): never => {
    throw new Error("Untrusted IPC sender");
  };

  ipcMain.handle(IPC.getPlatform, (event) => {
    if (!isTrustedIpcSender(event)) return refuse();
    return process.platform;
  });
  ipcMain.handle(IPC.getVersion, (event) => {
    if (!isTrustedIpcSender(event)) return refuse();
    return app.getVersion();
  });

  ipcMain.on(IPC.windowReady, (event) => {
    if (!isTrustedIpcSender(event)) return;
    // Secondary windows (assistant popup, wake listener) load app routes
    // too — only the main window's renderer may mark it ready.
    const main = getMainWindow();
    if (main && event.sender !== main.webContents) return;

    console.log("[Main] Renderer signaled ready");
    onWindowReady();
  });

  ipcMain.on(IPC.openExternal, (event, url: unknown) => {
    if (!isTrustedIpcSender(event)) return;
    if (typeof url !== "string") return;
    console.log("[Main] Opening external URL:", url);
    if (url.startsWith("https://") || url.startsWith("http://")) {
      // Hands the link to the OS browser, not a server-side fetch; the http(s) gate is the control.
      void shell.openExternal(url); // NOSONAR tssecurity:S5144
    }
  });

  ipcMain.on(IPC.wakeWordDetected, (event) => {
    if (!isTrustedIpcSender(event)) return;
    console.log("[Main] Wake word detected");
    showAssistantPopup("wake-word");
  });

  ipcMain.on(IPC.popupDismiss, (event) => {
    if (!isTrustedIpcSender(event)) return;
    dismissAssistantPopup();
  });

  ipcMain.on(IPC.popupResize, (event, height: number) => {
    if (!isTrustedIpcSender(event)) return;
    if (typeof height === "number" && Number.isFinite(height)) {
      resizeAssistantPopup(height);
    }
  });

  ipcMain.handle(
    IPC.desktopToolExecute,
    (event, request: DesktopToolRequest) => {
      if (!isTrustedIpcSender(event)) return refuse();
      return dispatchDesktopTool(request);
    },
  );

  ipcMain.handle(IPC.desktopToolPermissions, (event) => {
    if (!isTrustedIpcSender(event)) return refuse();
    return getPermissionStatus();
  });

  ipcMain.handle(
    IPC.desktopToolRequestPermission,
    (event, pane: DesktopPermissionPane) => {
      if (!isTrustedIpcSender(event)) return refuse();
      return requestPermission(pane);
    },
  );

  ipcMain.on(
    IPC.desktopToolOpenPermissionSettings,
    (event, pane: DesktopPermissionPane) => {
      if (!isTrustedIpcSender(event)) return;
      openPermissionSettings(pane);
    },
  );

  ipcMain.handle(
    IPC.desktopToolRequestFolderAccess,
    (event, folder: ProtectedFolder) => {
      if (!isTrustedIpcSender(event)) return refuse();
      return requestFolderAccess(folder);
    },
  );

  // Screen Recording grants only apply after relaunch — TCC keeps the
  // running process's old verdict, so the settings page offers a restart.
  ipcMain.on(IPC.desktopAppRelaunch, (event) => {
    if (!isTrustedIpcSender(event)) return;
    app.relaunch();
    app.exit(0);
  });

  ipcMain.handle(IPC.desktopSettingsGet, (event): DesktopSettingsSnapshot => {
    if (!isTrustedIpcSender(event)) return refuse();
    return {
      settings: getDesktopSettings(),
      icons: listAppIcons(),
    };
  });

  ipcMain.handle(
    IPC.desktopSettingsSetShortcut,
    (event, accelerator: string) => {
      if (!isTrustedIpcSender(event)) return refuse();
      return updatePopupShortcut(String(accelerator));
    },
  );

  ipcMain.handle(IPC.desktopSettingsSetIcon, (event, id: string) => {
    if (!isTrustedIpcSender(event)) return refuse();
    return setAppIcon(String(id));
  });

  ipcMain.handle(IPC.desktopSettingsSetWakeWord, (event, enabled: unknown) => {
    if (!isTrustedIpcSender(event)) return refuse();
    return setWakeWordEnabled(enabled === true);
  });

  // Only GAIA Cloud's web app may change servers, so a page served by a
  // self-hosted server can never repoint the app somewhere else.
  ipcMain.handle(IPC.desktopServerConnect, (event, address: unknown) => {
    if (!isTrustedIpcSender(event) || !isCloudAppSender(event)) {
      throw new Error("Servers can only be changed from the desktop app");
    }
    return connectSelfHostServer(String(address));
  });

  ipcMain.on(IPC.desktopServerUseCloud, (event) => {
    if (!isTrustedIpcSender(event) || !isCloudAppSender(event)) return;
    switchToGaiaCloud();
  });

  // Device bridge: pair/status/start/stop + server management, and the
  // main→renderer status push. Configures the host state dir up front so the
  // reads work immediately (no tunnel auto-start — Phase 4 owns launch policy).
  registerBridgeIpcHandlers();
}
