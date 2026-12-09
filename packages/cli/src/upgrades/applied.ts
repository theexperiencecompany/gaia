/**
 * Which data upgrade steps an install has applied: one record in
 * ~/.gaia/config.json, read by the runner, `gaia update` and `gaia restore`.
 * @module upgrades/applied
 */

import {
  type AppliedUpgrade,
  readConfig,
  updateConfig,
} from "../lib/config.js";
import { homeRelative } from "../lib/paths.js";
import { isNewerRelease } from "../lib/update-check.js";
import { MONGO_TO_POSTGRES } from "./steps/mongo-to-postgres.js";

/** The applied steps by id; folds in the field `gaia db migrate` wrote before steps existed. */
export function appliedUpgrades(): Record<string, AppliedUpgrade> {
  const config = readConfig();
  const legacy = config?.legacyDataMigratedAt;
  if (legacy === undefined) return config?.upgradeSteps ?? {};
  const upgradeSteps = {
    [MONGO_TO_POSTGRES]: { appliedAt: legacy },
    ...config?.upgradeSteps,
  };
  updateConfig({ upgradeSteps, legacyDataMigratedAt: undefined });
  return upgradeSteps;
}

export function recordUpgrade(id: string, applied: AppliedUpgrade): void {
  updateConfig({ upgradeSteps: { ...appliedUpgrades(), [id]: applied } });
}

/** Forget the steps applied after `at`: data restored from then predates them, so they run again. */
export function forgetUpgradesAppliedAfter(at: Date): string[] {
  const applied = appliedUpgrades();
  const forgotten = Object.keys(applied).filter(
    (id) => new Date(applied[id]?.appliedAt ?? 0) > at,
  );
  if (forgotten.length > 0) {
    updateConfig({
      upgradeSteps: Object.fromEntries(
        Object.entries(applied).filter(([id]) => !forgotten.includes(id)),
      ),
    });
  }
  return forgotten;
}

/**
 * Refuse a move to a release older than one an applied step upgraded the data for.
 * @throws Error naming the step, and the backup taken before it.
 */
export function assertDataReadableBy(target: string): void {
  for (const [id, applied] of Object.entries(appliedUpgrades())) {
    if (!applied.release || !isNewerRelease(applied.release, target)) continue;
    const backup = applied.backupDir
      ? `\nYour data from before it is backed up in ${homeRelative(applied.backupDir)}.`
      : "";
    throw new Error(
      `${target} can't read your data: it was upgraded for ${applied.release} (${id}, ${applied.appliedAt.slice(0, 10)}), and upgrades never run backwards.\nStay on ${applied.release} or a newer release.${backup}`,
    );
  }
}
