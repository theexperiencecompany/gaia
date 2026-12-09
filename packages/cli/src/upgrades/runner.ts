/**
 * Run an install's pending data upgrade steps before its app services start:
 * writers stopped, schema migrated, a backup taken, then each step run,
 * verified and only then recorded. The one place steps run.
 * @module upgrades/runner
 */

import * as path from "node:path";
import { runBackup } from "../commands/backup/flow.js";
import { runCommand } from "../lib/child-process.js";
import { readPinnedGaiaVersion } from "../lib/env-writer.js";
import { homeRelative, selfhostDir } from "../lib/paths.js";
import {
  composeFileArgs,
  getEnvFileArgs,
  selfhostComposeFiles,
} from "../lib/service-starter.js";
import { appliedUpgrades, recordUpgrade } from "./applied.js";
import { UPGRADE_STEPS } from "./registry.js";
import type {
  UpgradeInstall,
  UpgradeReporter,
  UpgradeStep,
} from "./upgrades.types.js";

/** The services that write GAIA's data: stopped for every step, and left stopped when one fails. */
export const WRITER_SERVICES = ["gaia-backend"];

/** The compose service that brings the schema to the release's head; steps read and write those tables. */
const SCHEMA_SERVICE = "migrate";

const PREPARE_PARTS = [
  { id: "stop", label: "Stopping GAIA's server" },
  { id: "schema", label: "Updating the database's tables" },
  { id: "backup", label: "Backing up your data first" },
] as const;

/** The command that resumes an upgrade: it reruns every pending step before starting GAIA. */
const RERUN_COMMAND = "gaia up";

export interface UpgradeOutcome {
  /** The ids of the steps this run applied, in order. */
  applied: string[];
}

export function upgradeInstall(
  repoPath: string,
  options: { build?: boolean } = {},
): UpgradeInstall {
  const dockerDir = selfhostDir(repoPath);
  return {
    repoPath,
    dockerDir,
    composeArgs: [
      ...composeFileArgs(selfhostComposeFiles({ build: options.build })),
      ...getEnvFileArgs(dockerDir),
    ],
    build: options.build === true,
    version: readPinnedGaiaVersion(repoPath),
  };
}

function stoppedNote(backupDir: string | undefined): string {
  const backup = backupDir
    ? ` Your data from before is backed up in ${homeRelative(backupDir)}.`
    : "";
  return `GAIA's server stays stopped so it never serves half-upgraded data.${backup}\nFix the cause above, then run '${RERUN_COMMAND}' to try again.`;
}

/** Stop the writers, bring the schema to head and back up; returns the backup's folder. */
async function prepare(
  install: UpgradeInstall,
  report: UpgradeReporter,
): Promise<string> {
  const docker = (args: string[]) =>
    runCommand("docker", ["compose", ...install.composeArgs, ...args], {
      cwd: install.dockerDir,
    });
  try {
    report.onPart("stop");
    await docker(["stop", ...WRITER_SERVICES]);
    report.onPart("schema");
    await docker([
      "run",
      "--rm",
      ...(install.build ? ["--build"] : []),
      SCHEMA_SERVICE,
    ]);
    report.onPart("backup");
    const backup = await runBackup();
    return path.dirname(backup.postgresFile);
  } catch (e) {
    throw new Error(
      `Your data wasn't upgraded: ${(e as Error).message}\n${stoppedNote(undefined)}`,
    );
  }
}

/**
 * Apply every registered step this install still needs, in order.
 * @throws Error at the first step that fails; it and every later step stay unrecorded.
 */
export async function runUpgradeSteps(
  install: UpgradeInstall,
  report: UpgradeReporter,
  steps: readonly UpgradeStep[] = UPGRADE_STEPS,
): Promise<UpgradeOutcome> {
  const applied = appliedUpgrades();
  const pending: UpgradeStep[] = [];
  for (const step of steps) {
    if (applied[step.id] === undefined && (await step.needed(install))) {
      pending.push(step);
    }
  }
  report.onPlan(
    pending.length === 0
      ? []
      : [...PREPARE_PARTS, ...pending.map(({ id, label }) => ({ id, label }))],
  );
  if (pending.length === 0) return { applied: [] };

  const backupDir = await prepare(install, report);
  for (const step of pending) {
    report.onPart(step.id);
    try {
      await step.run(install);
      await step.verify(install);
    } catch (e) {
      throw new Error(
        `${step.label} didn't finish: ${(e as Error).message}\n${stoppedNote(backupDir)}`,
      );
    }
    recordUpgrade(step.id, {
      appliedAt: new Date().toISOString(),
      release: install.version,
      backupDir,
    });
  }
  return { applied: pending.map((step) => step.id) };
}
