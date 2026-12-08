/**
 * The macOS application menu: Electron's default menus plus "Restart to
 * Update" in the app menu once an update has downloaded.
 *
 * @module app-menu
 */

import type { DesktopUpdateState } from "@gaia/shared/desktop-tools";
import { Menu, type MenuItemConstructorOptions } from "electron";
import {
  getUpdateState,
  onUpdateStateChange,
  restartToUpdate,
} from "./updater";

/** app.name is the npm package name (it keys userData and the Keychain), so menus name the app explicitly. */
const APP_NAME = "GAIA";

/** The "Restart to Update" menu item, or none while no update is ready. */
export function restartToUpdateItems(
  update: DesktopUpdateState,
): MenuItemConstructorOptions[] {
  if (!update.readyVersion) return [];
  return [
    {
      label: update.installing
        ? "Restarting…"
        : `Restart to Update ${update.readyVersion}`,
      enabled: !update.installing,
      click: restartToUpdate,
    },
  ];
}

function buildAppMenu(update: DesktopUpdateState): Menu {
  const updateItems = restartToUpdateItems(update);
  return Menu.buildFromTemplate([
    {
      label: APP_NAME,
      submenu: [
        { role: "about", label: `About ${APP_NAME}` },
        ...(updateItems.length > 0
          ? [{ type: "separator" } as const, ...updateItems]
          : []),
        { type: "separator" },
        { role: "services" },
        { type: "separator" },
        { role: "hide", label: `Hide ${APP_NAME}` },
        { role: "hideOthers" },
        { role: "unhide" },
        { type: "separator" },
        { role: "quit", label: `Quit ${APP_NAME}` },
      ],
    },
    { role: "fileMenu" },
    { role: "editMenu" },
    { role: "viewMenu" },
    { role: "windowMenu" },
  ]);
}

/** Install the app menu and rebuild it whenever the update state changes. macOS only. */
export function setupAppMenu(): void {
  if (process.platform !== "darwin") return;
  const render = (update: DesktopUpdateState): void =>
    Menu.setApplicationMenu(buildAppMenu(update));
  render(getUpdateState());
  onUpdateStateChange(render);
}
