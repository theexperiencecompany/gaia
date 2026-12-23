/**
 * Run an install's pending data upgrade steps before its app services start:
 * writers stopped, the steps an older schema needs, schema migrated, a backup
 * taken, then the rest; each step is run, verified and only then recorded. The one place steps run.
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

const STOP_PART = { id: "stop", label: "Stopping GAIA's server" };
const READY_PARTS = [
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

/** Bring the schema to head and back up; returns the backup's folder. */
async function readyData(
  install: UpgradeInstall,
  report: UpgradeReporter,
): Promise<string> {
  try {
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
    throw notUpgraded(e);
  }
}

function notUpgraded(cause: unknown): Error {
  return new Error(
    `Your data wasn't upgraded: ${(cause as Error).message}\n${stoppedNote(undefined)}`,
  );
}

/** Run, verify and record each step, in order; the first that fails throws and leaves the rest. */
async function applySteps(
  install: UpgradeInstall,
  report: UpgradeReporter,
  steps: readonly UpgradeStep[],
  backupDir?: string,
): Promise<void> {
  for (const step of steps) {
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
  const onOldSchema = pending.filter((step) => step.runsBeforeSchema);
  const onNewSchema = pending.filter((step) => !step.runsBeforeSchema);
  const lines = (steps: readonly UpgradeStep[]) =>
    steps.map(({ id, label }) => ({ id, label }));
  report.onPlan(
    pending.length === 0
      ? []
      : [
          STOP_PART,
          ...lines(onOldSchema),
          ...READY_PARTS,
          ...lines(onNewSchema),
        ],
  );
  if (pending.length === 0) return { applied: [] };

  report.onPart(STOP_PART.id);
  try {
    await stopWriters(install);
  } catch (e) {
    throw notUpgraded(e);
  }
  await applySteps(install, report, onOldSchema);
  const backupDir = await readyData(install, report);
  await applySteps(install, report, onNewSchema, backupDir);
  return { applied: [...onOldSchema, ...onNewSchema].map((step) => step.id) };
}
