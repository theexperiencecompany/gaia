import { join } from "node:path";
import { app } from "electron";

/** Absolute path of a file under apps/desktop/resources (extraResources when packaged). */
export function resourcePath(relative: string): string {
  return app.isPackaged
    ? join(process.resourcesPath, relative)
    : join(import.meta.dirname, "../../resources", relative);
}
