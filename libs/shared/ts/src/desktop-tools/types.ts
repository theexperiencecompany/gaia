/**
 * Desktop tool bridge types — shared between the web renderer (which relays
 * requests) and the Electron desktop app (which executes them).
 *
 * The backend pushes a `desktop_tool_request` message to the user's
 * WebSocket; the renderer hands it to the Electron main process over IPC and
 * POSTs the result back to `/api/v1/desktop/tool-result`.
 */

import type { DesktopToolResultRequest } from "../api/generated";

export const DESKTOP_TOOL_NAMES = [
  "screenshot",
  "read_clipboard",
  "write_clipboard",
  "open_app",
  "open_url",
  "list_windows",
] as const;

export type DesktopToolName = (typeof DESKTOP_TOOL_NAMES)[number];

export function isDesktopToolName(value: string): value is DesktopToolName {
  return (DESKTOP_TOOL_NAMES as readonly string[]).includes(value);
}

export interface DesktopToolRequest {
  request_id: string;
  /** Untrusted over the wire — the executor validates via isDesktopToolName. */
  tool: string;
  params: Record<string, unknown>;
  timeout_ms: number;
}

export type DesktopToolResult = DesktopToolResultRequest;

/** Payload of a successful `screenshot` action. */
export interface DesktopScreenshotData {
  /** PNG sized for model vision (long edge capped). */
  image_b64: string;
  /** Small JPEG for the chat UI card. */
  thumbnail_b64: string;
  width: number;
  height: number;
  source_width: number;
  source_height: number;
}

export interface DesktopWindowInfo {
  app: string;
  title: string;
}

/** Mirrors Electron's systemPreferences media access statuses. */
export type DesktopMediaAccessStatus =
  | "not-determined"
  | "granted"
  | "denied"
  | "restricted"
  | "unknown";

export interface DesktopPermissionStatus {
  microphone: DesktopMediaAccessStatus;
  screen: DesktopMediaAccessStatus;
  /** Accessibility (synthetic input / AX queries) has no "not determined". */
  accessibility: "granted" | "denied" | "unknown";
}

export type DesktopPermissionPane =
  | "microphone"
  | "screen"
  | "accessibility"
  | "full-disk";

/** macOS folders gated by a per-folder TCC prompt (the
 * NS<Folder>FolderUsageDescription strings). Reading one triggers the prompt. */
export type ProtectedFolder = "downloads" | "documents" | "desktop";

export interface FolderAccessResult {
  folder: ProtectedFolder;
  /** True if the app can read the folder now (the user allowed it or it was
   * already granted); false if macOS denied it. */
  granted: boolean;
}

/** Per-machine desktop preferences (never synced to the backend). */
export interface DesktopSettings {
  /** Electron accelerator that toggles the assistant popup. */
  popupShortcut: string;
  /** Selected app-icon id from the desktop icon registry. */
  appIcon: string;
  /** Bring the device-bridge tunnel up automatically on launch when this Mac
   * is paired, so it comes back online without a manual toggle. */
  bridgeAutoStart: boolean;
  /** Register the app as a macOS login item so it starts hidden (tray-only) at
   * login and keeps the paired device online unattended. */
  launchAtLogin: boolean;
  /** Origin of the self-hosted GAIA server the app loads, or null for GAIA Cloud. */
  selfHostOrigin: string | null;
  /** Listen for "Hey GAIA" in a hidden window. Off by default: it keeps the
   * microphone open and a renderer (~65 MB) running. */
  wakeWordEnabled: boolean;
  /** GAIA's opening has played on this machine, or was skipped; it plays once. */
  firstLaunchSeen: boolean;
}

/** Query param on the bundled /desktop-login that opens the self-hosted server
 * form; its value says why the form is shown. */
export const DESKTOP_SERVER_FORM_PARAM = "server";

export type DesktopServerFormReason = "choose" | "unreachable";

/** Outcome of pointing the desktop app at a self-hosted server; on success the
 * app relaunches against it. */
export type DesktopServerConnectResult =
  | { ok: true }
  | { ok: false; error: string };

export interface DesktopAppIconOption {
  id: string;
  label: string;
  /** Data-URL preview image for the picker grid. */
  preview: string;
}

/** The desktop app's update, as the sidebar shows it: the version that is
 * downloaded and installs on restart, or null when there is none. */
export interface DesktopUpdateState {
  readyVersion: string | null;
  /** "Restart to update" was chosen and the app is quitting to install. */
  installing: boolean;
}

/** Everything the desktop settings UI needs in one round trip. */
export interface DesktopSettingsSnapshot {
  settings: DesktopSettings;
  icons: DesktopAppIconOption[];
}

export interface DesktopShortcutUpdateResult {
  ok: boolean;
  /** The shortcut that is actually registered after the call. */
  shortcut: string;
  error: string | null;
}
