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
import { readAppliedUpgrades, recordAppliedUpgrade } from "./record.js";
import { UPGRADE_STEPS } from "./registry.js";
import type {
  UpgradeInstall,
  UpgradeReporter,
  UpgradeStep,
} from "./upgrades.types.js";

/** The services that write GAIA's data: stopped for every step, and left stopped when one fails. */
export const WRITER_SERVICES = ["gaia-backend"];

/** The release's image, brought to its schema alone: its data steps (post_deploy) wait for the next start, after the upgrade loaded the data they read. */
const SCHEMA_SERVICE = "migrate";
const SCHEMA_COMMAND = ["python", "-m", "scripts.migrate_schema"];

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

/**
 * The registered steps this install's data still needs, in order. Probes first,
 * so an install no step concerns never has its database touched.
 */
export async function pendingUpgrades(
  install: UpgradeInstall,
  steps: readonly UpgradeStep[] = UPGRADE_STEPS,
): Promise<UpgradeStep[]> {
  const verdicts = await Promise.all(steps.map((step) => step.needed(install)));
  const needed = steps.filter((_, index) => verdicts[index]);
  if (needed.length === 0) return [];
  const applied = await readAppliedUpgrades(install);
  return needed.filter((step) => applied[step.id] === undefined);
}

function stoppedNote(backupDir: string | undefined): string {
  const backup = backupDir
    ? ` Your data from before is backed up in ${homeRelative(backupDir)}.`
    : "";
  return `GAIA's server stays stopped so it never serves half-upgraded data.${backup}\nFix the cause above, then run '${RERUN_COMMAND}' to try again.`;
}

function compose(install: UpgradeInstall, args: string[]): Promise<void> {
  return runCommand("docker", ["compose", ...install.composeArgs, ...args], {
    cwd: install.dockerDir,
  });
}

/** Stop the services that write GAIA's data, so none serves or changes it while it isn't upgraded. */
export function stopWriters(install: UpgradeInstall): Promise<void> {
  return compose(install, ["stop", ...WRITER_SERVICES]);
}

/** Stop the writers, bring the schema to head and back up; returns the backup's folder. */
async function prepare(
  install: UpgradeInstall,
  report: UpgradeReporter,
): Promise<string> {
  try {
    report.onPart("stop");
    await stopWriters(install);
    report.onPart("schema");
    await compose(install, [
      "run",
      "--rm",
      ...(install.build ? ["--build"] : []),
      SCHEMA_SERVICE,
      ...SCHEMA_COMMAND,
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
  const pending = await pendingUpgrades(install, steps);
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
    await recordAppliedUpgrade(install, step.id);
  }
  return { applied: pending.map((step) => step.id) };
}
