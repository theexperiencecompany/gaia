/**
 * The page to reopen after "Restart to update". Squirrel relaunches the app
 * without arguments, so the route is kept in a file in userData and read once.
 *
 * @module resume-route
 */

import { readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { app } from "electron";
import { getAppOrigin } from "./server-config";

const RESUME_ROUTE_FILE = "resume-route";

function resumeRoutePath(): string {
  return join(app.getPath("userData"), RESUME_ROUTE_FILE);
}

/** Remember the app route of `url`; pages from any other origin are not kept. */
export function saveResumeRoute(url: string): void {
  const parsed = URL.parse(url);
  if (!parsed || parsed.origin !== getAppOrigin()) return;
  writeFileSync(
    resumeRoutePath(),
    `${parsed.pathname}${parsed.search}${parsed.hash}`,
    "utf-8",
  );
}

/** Read and forget the saved route; null when none was saved. */
export function takeResumeRoute(): string | null {
  const path = resumeRoutePath();
  let route: string;
  try {
    route = readFileSync(path, "utf-8");
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code === "ENOENT") return null;
    throw err;
  }
  rmSync(path, { force: true });
  return route.startsWith("/") ? route : null;
}

/** Forget the saved route, for an install that did not happen. */
export function clearResumeRoute(): void {
  rmSync(resumeRoutePath(), { force: true });
}
