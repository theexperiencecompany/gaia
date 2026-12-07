/**
 * Electron preload API typing and access — the single source of truth for
 * `window.api` on the web side. Plain module (no "use client") so both React
 * hooks and non-React modules (axios client, stream handlers) can use it.
 */

import type { AddOptions } from "@shared/bridge-core/config-builders";
import type {
  BridgeInvokeResult,
  BridgeStatus,
  DeviceServerView,
} from "@shared/bridge-core/ipc.types";
import type {
  DesktopPermissionPane,
  DesktopPermissionStatus,
  DesktopServerConnectResult,
  DesktopSettingsSnapshot,
  DesktopShortcutUpdateResult,
  DesktopToolRequest,
  DesktopToolResult,
  DesktopUpdateState,
  FolderAccessResult,
  ProtectedFolder,
} from "@shared/desktop-tools";

/** The API surface exposed by the desktop app's preload script. */
export interface ElectronAPI {
  getPlatform: () => Promise<NodeJS.Platform>;
  getVersion: () => Promise<string>;
  isElectron: boolean;
  signalReady: () => void;
  openExternal: (url: string) => void;
  onAuthRedirecting: (callback: () => void) => () => void;
  notifyWakeWord: () => void;
  dismissPopup: () => void;
  resizePopup: (height: number) => void;
  onPopupActivate: (
    callback: (data: { trigger: "wake-word" | "shortcut" }) => void,
  ) => () => void;
  onPopupDeactivate: (callback: () => void) => () => void;
  executeDesktopTool: (
    request: DesktopToolRequest,
  ) => Promise<DesktopToolResult>;
  getDesktopPermissions: () => Promise<DesktopPermissionStatus>;
  openPermissionSettings: (pane: DesktopPermissionPane) => void;
  requestDesktopPermission: (
    pane: DesktopPermissionPane,
  ) => Promise<DesktopPermissionStatus>;
  requestFolderAccess: (folder: ProtectedFolder) => Promise<FolderAccessResult>;
  relaunchDesktopApp: () => void;
  getDesktopSettings: () => Promise<DesktopSettingsSnapshot>;
  setPopupShortcut: (
    accelerator: string,
  ) => Promise<DesktopShortcutUpdateResult>;
  setAppIcon: (id: string) => Promise<boolean>;
  /** Validate a self-hosted server; on success the app relaunches against it.
   * The desktop app accepts this only from GAIA Cloud's web app. */
  connectSelfHostServer: (
    address: string,
  ) => Promise<DesktopServerConnectResult>;
  /** Forget the self-hosted server and relaunch against GAIA Cloud. */
  switchToGaiaCloud: () => void;
  /** Update methods; optional because desktop builds before 0.10 lack them
   * and still load this web app. */
  getUpdateState?: () => Promise<DesktopUpdateState>;
  onUpdateStateChanged?: (
    callback: (state: DesktopUpdateState) => void,
  ) => () => void;
  restartToUpdate?: () => Promise<void>;
  /** Optional: desktop builds before 0.10 always run the wake word and lack it. */
  setWakeWordEnabled?: (enabled: boolean) => Promise<void>;
  /** Device bridge control surface (pair, tunnel run/stop, MCP servers). Every
   * call resolves to a {@link BridgeInvokeResult} envelope; the device refresh
   * token never crosses this boundary. */
  bridge: {
    pair: () => Promise<BridgeInvokeResult<BridgeStatus>>;
    status: () => Promise<BridgeInvokeResult<BridgeStatus>>;
    start: () => Promise<BridgeInvokeResult<BridgeStatus>>;
    stop: () => Promise<BridgeInvokeResult<BridgeStatus>>;
    listServers: () => Promise<BridgeInvokeResult<DeviceServerView[]>>;
    addServer: (
      opts: AddOptions,
    ) => Promise<BridgeInvokeResult<DeviceServerView[]>>;
    retryServer: (
      key: string,
    ) => Promise<BridgeInvokeResult<DeviceServerView[]>>;
    removeServer: (
      key: string,
    ) => Promise<BridgeInvokeResult<DeviceServerView[]>>;
    onStatusChanged: (callback: (status: BridgeStatus) => void) => () => void;
    onServersChanged: (
      callback: (servers: DeviceServerView[]) => void,
    ) => () => void;
  };
}

/** Type guard: `win.api` exists and is the Electron preload API. */
function hasElectronAPI(
  win: Window | undefined,
): win is Window & { api: ElectronAPI } {
  return (
    win !== undefined &&
    "api" in win &&
    typeof win.api === "object" &&
    win.api !== null &&
    "isElectron" in win.api &&
    win.api.isElectron === true
  );
}

/** The preload API, or null outside the desktop app (including SSR). */
export function getElectronAPI(): ElectronAPI | null {
  // In SSR globalThis.window is undefined, which the guard handles directly.
  return hasElectronAPI(globalThis.window) ? globalThis.window.api : null;
}

/** Header the backend reads to surface desktop-only tools. */
const CLIENT_TYPE_HEADER = "X-Client-Type";
const DESKTOP_CLIENT_TYPE = "desktop";

/** `X-Client-Type: desktop` when running in the desktop app, else nothing. */
export function desktopClientHeaders(): Record<string, string> {
  return getElectronAPI() ? { [CLIENT_TYPE_HEADER]: DESKTOP_CLIENT_TYPE } : {};
}
