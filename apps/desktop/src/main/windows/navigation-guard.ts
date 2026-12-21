import { type BrowserWindow, type Event, shell } from "electron";
import { getAppOrigin, getCloudOrigin } from "../server-config";
import { classifyNavigation } from "./navigation-policy";

/** Install the app-origin navigation/window-open policy on a privileged window. */
export function installNavigationGuards(win: BrowserWindow): void {
  const allowedOrigins = new Set([getAppOrigin(), getCloudOrigin()]);

  const guard = (event: Event, url: string): void => {
    const decision = classifyNavigation(url, allowedOrigins);
    if (decision === "allow") return;
    event.preventDefault();
    if (decision === "open-external") {
      shell.openExternal(url).catch((err) => {
        console.error("[Main] Failed to open external URL:", err);
      });
    }
  };

  win.webContents.setWindowOpenHandler((details) => {
    if (
      details.url.startsWith("https://") ||
      details.url.startsWith("http://")
    ) {
      shell.openExternal(details.url).catch((err) => {
        console.error("[Main] Failed to open external URL:", err);
      });
    }
    return { action: "deny" };
  });
  win.webContents.on("will-navigate", guard);
  win.webContents.on("will-redirect", guard);
  win.webContents.on("will-attach-webview", (event) => {
    event.preventDefault();
  });
}
