/**
 * Refuse a move to a release older than the data: going back past an applied
 * step is a restore of the backup taken right before it.
 * @module upgrades/applied
 */

import { resolveBackupOutputDir } from "../commands/backup/flow.js";
import {
  backupFileSet,
  backupStamps,
  backupTakenAt,
} from "../lib/backup-files.js";
import { homeRelative } from "../lib/paths.js";
import { isNewerRelease } from "../lib/update-check.js";
import { readAppliedUpgrades } from "./record.js";
import type { UpgradeInstall } from "./upgrades.types.js";

/** The restore that takes the data back to before a step applied, or null when no backup from then is left. */
function restoreBefore(repoPath: string, appliedAt: string): string | null {
  const dir = resolveBackupOutputDir(repoPath);
  const stamp = backupStamps(dir)
    .filter((s) => backupTakenAt(s) <= new Date(appliedAt))
    .at(-1);
  if (!stamp) return null;
  const files = backupFileSet(dir, stamp);
  return `gaia restore --postgres ${homeRelative(files.postgresFile)} --env ${homeRelative(files.apiEnvFile)}`;
}

/**
 * Throw unless `target` can read the install's data.
 * @throws Error naming the step and the exact restore that goes back past it.
 */
export async function assertDataReadableBy(
  install: UpgradeInstall,
  target: string,
): Promise<void> {
  const applied = await readAppliedUpgrades(install);
  for (const [id, step] of Object.entries(applied)) {
    if (!isNewerRelease(step.release, target)) continue;
    const restore = restoreBefore(install.repoPath, step.appliedAt);
    const way = restore
      ? `To go back, first restore the data from before it:\n  ${restore}\nthen run this again.`
      : `The backup taken before it is no longer in ${homeRelative(resolveBackupOutputDir(install.repoPath))}, so stay on ${step.release} or newer.`;
    throw new Error(
      `${target} can't read your data: it was upgraded for ${step.release} (${id}, ${step.appliedAt.slice(0, 10)}).\n${way}`,
    );
  }
}
