/**
 * The frame GAIA's main and sign-in windows share, so one can take the other's place.
 *
 * @module windows/app-frame
 */

import { type BrowserWindowConstructorOptions, screen } from "electron";
import { resourcePath } from "../resources";
import { resolveNormalBounds } from "./window-geometry";

export function appFrame(): BrowserWindowConstructorOptions {
  return {
    ...resolveNormalBounds(screen.getPrimaryDisplay().workArea),
    minWidth: 1024,
    minHeight: 700,
    show: true,
    autoHideMenuBar: true,
    titleBarStyle: "hiddenInset",
    trafficLightPosition: { x: 16, y: 16 },
    icon: resourcePath("icons/256x256.png"),
  };
}
