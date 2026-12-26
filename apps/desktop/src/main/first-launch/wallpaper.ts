/**
 * The picture on a screen's desktop, for the first launch to darken and blur.
 * macOS never shows an app what is under its window, so the picture is redrawn.
 *
 * @module first-launch/wallpaper
 */

import { execFile } from "node:child_process";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { promisify } from "node:util";
import { screen } from "electron";

const run = promisify(execFile);

/** Sharp enough for a retina screen, small enough to hand to a page. */
const LONGEST_SIDE_PX = "3024";
/** What macOS answers with when it is a photo shuffle or a moving picture. */
const STAND_IN = "/DefaultDesktop.heic";

const FIND_PICTURE_JXA = `
ObjC.import("AppKit");
function run([index]) {
  const wanted = $.NSScreen.screens.js[Number(index)];
  return $.NSWorkspace.sharedWorkspace.desktopImageURLForScreen(wanted).path.js;
}`;

/** The display's wallpaper as a data URL, or null when macOS will not say which it is. */
export async function readWallpaper(displayId: number): Promise<string | null> {
  const index = screen.getAllDisplays().findIndex(({ id }) => id === displayId);
  const folder = await mkdtemp(join(tmpdir(), "gaia-wallpaper-"));
  try {
    const found = await run("/usr/bin/osascript", [
      "-l",
      "JavaScript",
      "-e",
      FIND_PICTURE_JXA,
      `${index}`,
    ]);
    const picture = found.stdout.trim();
    if (!picture || picture.endsWith(STAND_IN)) return null;
    const copy = join(folder, "wallpaper.jpg");
    await run("/usr/bin/sips", [
      "-s",
      "format",
      "jpeg",
      "-Z",
      LONGEST_SIDE_PX,
      picture,
      "--out",
      copy,
    ]);
    const bytes = await readFile(copy);
    return `data:image/jpeg;base64,${bytes.toString("base64")}`;
  } catch (error) {
    // A folder of our own that is dark from the start looks right without it.
    console.warn("[FirstLaunch] No wallpaper to show:", error);
    return null;
  } finally {
    await rm(folder, { recursive: true, force: true });
  }
}
