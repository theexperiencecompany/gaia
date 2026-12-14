import { readFile } from "node:fs/promises";
import { join } from "node:path";

import type { MyApps } from "../../explore/myApps";
import type { MigratedFile, ParityFile } from "./realTypes";

const DATA_DIR_VARIABLE = "TASKS_REAL_DATA_DIR";

/** The directory holding migrated.json and parity.json, or undefined when the variable is unset. */
export function realDataDir(): string | undefined {
  return process.env[DATA_DIR_VARIABLE] || undefined;
}

export const NO_DATA_LINE = `Set ${DATA_DIR_VARIABLE} to the folder with migrated.json and parity.json, then restart the dev server.`;

async function readJson<T>(dir: string, file: string): Promise<T> {
  return JSON.parse(await readFile(join(dir, file), "utf8")) as T;
}

export const loadMigrated = (dir: string) =>
  readJson<MigratedFile>(dir, "migrated.json");

/** explore.json: each user's app statuses and the apps they built, keyed like migrated.json. */
export const loadExploreApps = (dir: string) =>
  readJson<{ users: Record<string, MyApps> }>(dir, "explore.json");

export const loadParity = (dir: string) =>
  readJson<ParityFile>(dir, "parity.json");

/** The ids of the users in the file, in file order; "User 1" is the first. */
export const userIds = (migrated: MigratedFile) => Object.keys(migrated.users);

/** The ?user= value of the user the page shows: a 1-based position, the first when unset or unknown. */
export function pickUser(
  migrated: MigratedFile,
  param: string | undefined,
): { index: number; id: string } {
  const ids = userIds(migrated);
  const index = Math.min(Math.max(Number(param) || 1, 1), ids.length);
  return { index, id: ids[index - 1] };
}
