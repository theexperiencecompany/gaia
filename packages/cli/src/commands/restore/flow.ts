/**
 * Restore flow — put back apps/api/.env (the key the stored credentials are
 * encrypted under), then re-load the PostgreSQL dump and volumes. A backup
 * taken before GAIA moved to PostgreSQL holds a MongoDB dump and is refused.
 *
 * Mirrors `backup/flow.ts`: validates the files, then runs the container commands.
 *
 * @module commands/restore/flow
 */

import * as fs from "node:fs";
import * as path from "node:path";
import { execa } from "execa";
import {
  backupFileSet,
  latestBackupStamp,
  legacyMongoDump,
} from "../../lib/backup-files.js";
import type { ComposePhase } from "../../lib/compose-progress.types.js";
import {
  describeDockerProblem,
  getDockerAccess,
} from "../../lib/docker-access.js";
import {
  copyEnvFileOwnerOnly,
  readDockerComposePortOverrides,
} from "../../lib/env-writer.js";
import { apiEnvPath, findInstallRoot } from "../../lib/install-root.js";
import {
  homeRelative,
  SELFHOST_COMPOSE_FILE,
  selfhostDir,
} from "../../lib/paths.js";
import { startServices } from "../../lib/service-starter.js";
import {
  type VolumeFile,
  volumeRestoreScript,
} from "../../lib/volume-backups.js";
import {
  pendingUpgrades,
  stopWriters,
  upgradeInstall,
} from "../../upgrades/runner.js";

export interface RestoreOptions {
  postgresFile?: string;
  /** The backup's apps/api/.env; its INSTANCE_SECRET decrypts the dump's credentials. */
  apiEnvFile?: string;
  fromDir?: string;
  dryRun?: boolean;
}

export interface ResolvedRestoreFiles {
  postgresFile?: string;
  apiEnvFile?: string;
  volumeFiles: VolumeFile[];
  /** The run's MongoDB dump: the backup predates PostgreSQL and cannot be restored. */
  legacyMongoDump?: string;
}

/** Why a backup taken before GAIA moved to PostgreSQL is refused, and the way through. */
export function legacyBackupMessage(mongoDump: string): string {
  return (
    `This backup is from before GAIA moved to PostgreSQL: its data is a MongoDB dump (${path.basename(mongoDump)}) this version can't load.\n` +
    "Restore it with the GAIA release that took it, then run 'gaia update': it moves the data into PostgreSQL."
  );
}

export function resolveRestoreFiles(
  options: RestoreOptions,
): ResolvedRestoreFiles {
  if (options.fromDir) {
    const dir = path.resolve(options.fromDir);
    const stamp = latestBackupStamp(dir);
    if (!stamp) return { volumeFiles: [] };
    // Every file of the newest run, and only that run: mixing runs would
    // pair a dump with another run's files or INSTANCE_SECRET.
    const files = backupFileSet(dir, stamp);
    const present = (file: string): string | undefined =>
      fs.existsSync(file) ? file : undefined;
    return {
      postgresFile: options.postgresFile ?? present(files.postgresFile),
      apiEnvFile: options.apiEnvFile ?? present(files.apiEnvFile),
      volumeFiles: files.volumeFiles.filter((v) => fs.existsSync(v.file)),
      legacyMongoDump: legacyMongoDump(dir, stamp),
    };
  }
  return {
    postgresFile: options.postgresFile,
    apiEnvFile: options.apiEnvFile,
    volumeFiles: [],
  };
}

/** What a restore of these files cannot guarantee, said before it runs. */
export function restoreWarnings(files: ResolvedRestoreFiles): string[] {
  if (!files.postgresFile || files.apiEnvFile) return [];
  return [
    "Restoring PostgreSQL without the backup's apps/api/.env: the stored provider credentials decrypt only under the INSTANCE_SECRET they were saved with. " +
      "If this install's apps/api/.env is not the one the dump was taken with, they will not decrypt. Pass the backup's api-env-<stamp>.env with --env, or restore with --from <dir>.",
  ];
}

export function getRestoreCommands(files: ResolvedRestoreFiles): string[] {
  const { postgresFile, apiEnvFile, volumeFiles } = files;
  const cmds: string[] = [];
  if (apiEnvFile) {
    cmds.push(`install -m 600 ${apiEnvFile} ../../apps/api/.env`);
  }
  if (postgresFile) {
    cmds.push(
      `docker compose -f docker-compose.selfhost.yml exec -T postgres psql -U postgres -d langgraph -c 'DROP SCHEMA public CASCADE; CREATE SCHEMA public;'`,
    );
    cmds.push(
      `cat ${postgresFile} | docker compose -f docker-compose.selfhost.yml exec -T postgres psql -U postgres -d langgraph`,
    );
  }
  for (const { volume, file } of volumeFiles) {
    cmds.push(
      `docker run --rm -v ${volume}:/data -v ${path.dirname(file)}:/backups alpine sh -c "${volumeRestoreScript(path.basename(file))}"`,
    );
  }
  return cmds;
}

/** What a restore puts back, in order: the lines under its step. */
export function restoreParts(
  files: ResolvedRestoreFiles,
): { id: string; label: string }[] {
  return [
    ...(files.apiEnvFile ? [{ id: "settings", label: "Settings" }] : []),
    ...(files.postgresFile ? [{ id: "postgres", label: "PostgreSQL" }] : []),
    ...files.volumeFiles.map((v) => ({ id: v.volume, label: v.label })),
  ];
}

/** What a restore tells its caller as it goes. */
export interface RestoreReporter {
  /** The id of each restoreParts entry as the restore starts on it. */
  onPart: (id: string) => void;
  /** The restart: compose's phases, once every part is back. */
  onRestart: (phase: ComposePhase) => void;
}

/** What a restore left behind: the install, and either GAIA restarted or the upgrades its data waits for. */
export interface RestoreOutcome {
  repoPath: string;
  startedServices: number;
  /** The labels of the upgrade steps the restored data needs; GAIA's server is left stopped until 'gaia up' runs them. */
  pendingUpgrades: string[];
}

/**
 * Put the backup's files back, then restart the stack so it loads them. Data
 * that predates an upgrade step stays as restored, with the server stopped,
 * so it can either be upgraded ('gaia up') or opened by an older release.
 */
export async function runRestore(
  options: RestoreOptions,
  report: RestoreReporter,
): Promise<RestoreOutcome> {
  const repoPath = findInstallRoot();
  if (!repoPath) {
    throw new Error(
      "GAIA isn't installed here, so there is nothing to restore into.\nInstall it with 'gaia up', then restore.",
    );
  }
  const dockerDir = selfhostDir(repoPath);
  const composeFile = path.join(dockerDir, SELFHOST_COMPOSE_FILE);
  if (!fs.existsSync(composeFile)) {
    throw new Error(
      `${homeRelative(repoPath)} is missing its setup files, so nothing can be restored.\nRun 'gaia up' to restore them.`,
    );
  }

  const resolved = resolveRestoreFiles(options);
  const { postgresFile, apiEnvFile, volumeFiles } = resolved;

  if (resolved.legacyMongoDump) {
    throw new Error(legacyBackupMessage(resolved.legacyMongoDump));
  }

  if (!postgresFile && !apiEnvFile && volumeFiles.length === 0) {
    throw new Error(
      "No backup to restore was given.\nPoint at the folder 'gaia backup' saved to: gaia restore --from <folder>",
    );
  }

  if (apiEnvFile && !fs.existsSync(apiEnvFile))
    throw new Error(`apps/api/.env backup not found: ${apiEnvFile}`);
  if (postgresFile && !fs.existsSync(postgresFile))
    throw new Error(`Postgres backup not found: ${postgresFile}`);
  for (const { label, file } of volumeFiles) {
    if (!fs.existsSync(file))
      throw new Error(`${label} backup not found: ${file}`);
  }

  if (options.dryRun) {
    return { repoPath, startedServices: 0, pendingUpgrades: [] };
  }

  const access = await getDockerAccess();
  if (access !== "ready") {
    const problem = await describeDockerProblem(access);
    throw new Error(
      `${problem.summary}, so nothing can be restored.\n${problem.fix}`,
    );
  }

  if (apiEnvFile) {
    report.onPart("settings");
    restoreApiEnv(apiEnvFile, repoPath);
  }

  if (postgresFile) {
    report.onPart("postgres");
    // Start from empty schema so restore doesn't collide with existing tables.
    try {
      await execa(
        "docker",
        [
          "compose",
          "-f",
          SELFHOST_COMPOSE_FILE,
          "exec",
          "-T",
          "postgres",
          "psql",
          "-U",
          "postgres",
          "-d",
          "langgraph",
          "-c",
          "DROP SCHEMA public CASCADE; CREATE SCHEMA public;",
        ],
        { cwd: dockerDir },
      );
    } catch (e) {
      throw new Error(
        `PostgreSQL couldn't be cleared for the restore: ${(e as Error).message}`,
      );
    }

    try {
      const proc = execa(
        "docker",
        [
          "compose",
          "-f",
          SELFHOST_COMPOSE_FILE,
          "exec",
          "-T",
          "postgres",
          "psql",
          "-U",
          "postgres",
          "-d",
          "langgraph",
        ],
        { cwd: dockerDir, stdin: "pipe", stderr: "pipe" },
      );
      const read = fs.createReadStream(postgresFile);
      if (!proc.stdin) throw new Error("Failed to pipe postgres restore stdin");
      read.pipe(proc.stdin);
      await proc;
    } catch (e) {
      throw new Error(`PostgreSQL wasn't restored: ${(e as Error).message}`);
    }
  }

  await restoreVolumes(volumeFiles, dockerDir, report);

  const install = upgradeInstall(repoPath);
  const pending = await pendingUpgrades(install);
  if (pending.length > 0) {
    await stopWriters(install);
    return {
      repoPath,
      startedServices: 0,
      pendingUpgrades: pending.map((step) => step.label),
    };
  }

  // The `gaia start` path: the same compose files (the code sandbox included),
  // and compose recreates every container whose env files changed.
  const { startedServices } = await startServices(
    repoPath,
    "selfhost",
    undefined,
    readDockerComposePortOverrides(repoPath),
    report.onRestart,
  );
  return { repoPath, startedServices, pendingUpgrades: [] };
}

/** Put each volume's tarball back: alpine tar restores mirroring backup (lib/volume-backups.ts). */
async function restoreVolumes(
  volumeFiles: VolumeFile[],
  dockerDir: string,
  report: RestoreReporter,
): Promise<void> {
  // A missing volume is created implicitly by `docker run -v`.
  for (const { file, volume, label } of volumeFiles) {
    report.onPart(volume);
    try {
      await execa(
        "docker",
        [
          "run",
          "--rm",
          "-v",
          `${volume}:/data`,
          "-v",
          `${path.dirname(file)}:/backups`,
          "alpine",
          "sh",
          "-c",
          volumeRestoreScript(path.basename(file)),
        ],
        { cwd: dockerDir },
      );
    } catch (e) {
      throw new Error(`${label} wasn't restored: ${(e as Error).message}`);
    }
  }
}

/**
 * Put the backup's apps/api/.env back (the replaced file is kept as .env.bak):
 * the restored dump's credentials decrypt only under its INSTANCE_SECRET.
 */
export function restoreApiEnv(apiEnvFile: string, repoPath: string): void {
  copyEnvFileOwnerOnly(apiEnvFile, apiEnvPath(repoPath));
}
