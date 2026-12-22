/**
 * The "Upgrading your data" row a start screen shows before its services
 * start: left out when no step is pending, one line per part otherwise.
 * @module upgrades/upgrade-row
 */

import {
  advanceSubstep,
  findStep,
  finishStep,
  skipStep,
  startStep,
} from "../lib/run-steps.js";
import type { CLIStore } from "../ui/store.js";
import { runUpgradeSteps, upgradeInstall } from "./runner.js";
import type { UpgradeReporter } from "./upgrades.types.js";

export const UPGRADE_STEP = {
  id: "upgrade",
  label: "Upgrading your data",
  doneLabel: "Upgraded your data",
} as const;

/** Drives the upgrade row from the runner: skipped when nothing is pending. */
export function upgradeRowReporter(store: CLIStore): UpgradeReporter {
  let parts: readonly { id: string; label: string }[] = [];
  return {
    onPlan: (planned) => {
      parts = planned;
      if (planned.length === 0) skipStep(store, UPGRADE_STEP.id);
      else startStep(store, UPGRADE_STEP.id);
    },
    onPart: (id) => advanceSubstep(store, UPGRADE_STEP.id, parts, id),
  };
}

/**
 * Apply the install's pending data upgrades on the upgrade row, finishing it.
 * @throws Error from the runner; the row is left running for the caller's failure.
 */
export async function upgradeData(
  store: CLIStore,
  repoPath: string,
  options: { build?: boolean } = {},
): Promise<void> {
  await runUpgradeSteps(
    upgradeInstall(repoPath, options),
    upgradeRowReporter(store),
  );
  if (findStep(store, UPGRADE_STEP.id)?.state === "active") {
    finishStep(store, UPGRADE_STEP.id);
  }
}
