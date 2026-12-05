/**
 * `gaia db migrate` — move an install's data from the MongoDB volume a release
 * before PostgreSQL left behind into the stack's PostgreSQL.
 *
 * A temporary MongoDB container opens the old volume on the compose network,
 * the api image's `db-transfer` copies it into POSTGRES_URL, and the temporary
 * container is removed whether the copy worked or not. The old volume is kept.
 *
 * @module commands/db/flow
 */

import { randomBytes } from "node:crypto";
import * as fs from "node:fs";
import * as path from "node:path";
import { execa } from "execa";
import { runCommand } from "../../lib/child-process.js";
import { readConfig, updateConfig } from "../../lib/config.js";
import {
  COMPOSE_PROJECT_BY_MODE,
  dockerVolumeExists,
  getComposeProjectContainers,
} from "../../lib/docker.js";
import {
  describeDockerProblem,
  getDockerAccess,
} from "../../lib/docker-access.js";
import { delay } from "../../lib/flow-utils.js";
import { findInstallRoot } from "../../lib/install-root.js";
import {
  homeRelative,
  SELFHOST_COMPOSE_FILE,
  selfhostDir,
} from "../../lib/paths.js";
import { selfhostComposeArgs } from "../../lib/service-starter.js";

const PROJECT = COMPOSE_PROJECT_BY_MODE.selfhost;

/** The volume the `mongo` service of a release before PostgreSQL stored everything in. */
export const LEGACY_MONGO_VOLUME = `${PROJECT}_mongo_data`;

/** The MongoDB release that wrote the volume; a newer major could refuse its files. */
export const SOURCE_IMAGE = "mongo:8.3.13";
export const SOURCE_CONTAINER = `${PROJECT}-mongo-source`;
const COMPOSE_NETWORK = `${PROJECT}_gaia_network`;

/** db-transfer refuses a source login that is not read-only, so it reads as this user. */
const READER_USER = "gaia-migrate";
const READER_PASSWORD_ENV = "GAIA_MIGRATE_READER_PASSWORD";
export const SOURCE_URI_ENV = "MIGRATION_SOURCE_MONGO_URI";

/** The stack service whose image and settings (POSTGRES_URL) the transfer runs with. */
export const TRANSFER_SERVICE = "migrate";
export const TRANSFER_COMMAND = ["db-transfer"];

/** The services that write to PostgreSQL, stopped so nothing writes during the copy. */
export const WRITER_SERVICES = ["gaia-backend", "arq_worker"];

const SOURCE_READY_ATTEMPTS = 60;
const SOURCE_READY_INTERVAL_MS = 1000;
const SOURCE_LOG_TAIL_LINES = 20;

/** On kernel 6.19+ mongod crashes in TCMalloc unless rseq is off (SERVER-121912). */
const SECCOMP_PROFILE = "seccomp-mongo.json";
const RSEQ_OFF = "GLIBC_TUNABLES=glibc.pthread.rseq=0";

const UPSERT_READER_SCRIPT = `
const admin = db.getSiblingDB("admin");
const pwd = process.env.${READER_PASSWORD_ENV};
const roles = [{ role: "readAnyDatabase", db: "admin" }];
if (admin.getUser("${READER_USER}")) admin.updateUser("${READER_USER}", { pwd, roles });
else admin.createUser({ user: "${READER_USER}", pwd, roles });
`;

export type MigratePart = "stop" | "source" | "transfer";

/** What the migration tells its caller as it goes. */
export interface MigrateReporter {
  /** Each part's id as the migration starts on it. */
  onPart: (id: MigratePart) => void;
}

export type MigrateOutcome =
  | { kind: "migrated"; repoPath: string }
  | { kind: "already-migrated"; at: string }
  | { kind: "nothing-to-migrate" };

/** Move the old MongoDB volume's data into PostgreSQL; the writers stay stopped on failure. */
export async function runDbMigrate(
  report: MigrateReporter,
): Promise<MigrateOutcome> {
  const repoPath = findInstallRoot();
  if (!repoPath) {
    throw new Error(
      "GAIA isn't installed here, so there is no data to move.\nInstall it with 'gaia up'.",
    );
  }
  const dockerDir = selfhostDir(repoPath);
  if (!fs.existsSync(path.join(dockerDir, SELFHOST_COMPOSE_FILE))) {
    throw new Error(
      `${homeRelative(repoPath)} is missing its setup files, so its data can't be moved.\nRun 'gaia update' to restore them.`,
    );
  }

  const migratedAt = readConfig()?.legacyDataMigratedAt;
  if (migratedAt) return { kind: "already-migrated", at: migratedAt };

  const access = await getDockerAccess();
  if (access !== "ready") {
    const problem = await describeDockerProblem(access);
    throw new Error(
      `${problem.summary}, so the data can't be moved.\n${problem.fix}`,
    );
  }
  if (!(await dockerVolumeExists(LEGACY_MONGO_VOLUME))) {
    return { kind: "nothing-to-migrate" };
  }
  const containers = await getComposeProjectContainers(PROJECT);
  if (
    !containers.some((c) => c.service === "postgres" && c.state === "running")
  ) {
    throw new Error(
      "GAIA's database isn't running, so the data can't be moved into it.\nStart it with 'gaia start', then try again.",
    );
  }

  const compose = selfhostComposeArgs(dockerDir);
  report.onPart("stop");
  await runCommand("docker", [...compose, "stop", ...WRITER_SERVICES], {
    cwd: dockerDir,
  });

  const password = randomBytes(24).toString("hex");
  try {
    report.onPart("source");
    await withSourceContainer(dockerDir, password, async () => {
      report.onPart("transfer");
      await runCommand(
        "docker",
        [
          ...compose,
          "run",
          "--rm",
          "--no-deps",
          "-e",
          SOURCE_URI_ENV,
          TRANSFER_SERVICE,
          ...TRANSFER_COMMAND,
        ],
        {
          cwd: dockerDir,
          env: {
            [SOURCE_URI_ENV]: `mongodb://${READER_USER}:${password}@${SOURCE_CONTAINER}:27017/?authSource=admin`,
          },
        },
      );
    });
  } catch (e) {
    throw new Error(
      `Your data wasn't moved into PostgreSQL: ${(e as Error).message}\nGAIA's server stays stopped so it doesn't serve half-moved data. Fix the cause and run 'gaia db migrate' again.`,
    );
  }

  updateConfig({ legacyDataMigratedAt: new Date().toISOString() });
  return { kind: "migrated", repoPath };
}

/** Run `work` while a temporary MongoDB serves the old volume; the container is always removed. */
async function withSourceContainer(
  dockerDir: string,
  password: string,
  work: () => Promise<void>,
): Promise<void> {
  // A container left by an interrupted run would hold the volume's lock.
  await removeSourceContainer(dockerDir);
  let failure: unknown;
  try {
    await runCommand(
      "docker",
      [
        "run",
        "--detach",
        "--name",
        SOURCE_CONTAINER,
        "--network",
        COMPOSE_NETWORK,
        "--volume",
        `${LEGACY_MONGO_VOLUME}:/data/db`,
        "--env",
        RSEQ_OFF,
        "--security-opt",
        `seccomp=${path.join(dockerDir, SECCOMP_PROFILE)}`,
        SOURCE_IMAGE,
      ],
      { cwd: dockerDir },
    );
    await waitForSource(dockerDir);
    await runCommand(
      "docker",
      [
        "exec",
        "--env",
        READER_PASSWORD_ENV,
        SOURCE_CONTAINER,
        "mongosh",
        "--quiet",
        "--eval",
        UPSERT_READER_SCRIPT,
      ],
      { cwd: dockerDir, env: { [READER_PASSWORD_ENV]: password } },
    );
    await work();
  } catch (e) {
    failure = e;
  }
  try {
    await removeSourceContainer(dockerDir);
  } catch (e) {
    if (failure === undefined) throw e;
  }
  if (failure !== undefined) throw failure;
}

async function removeSourceContainer(dockerDir: string): Promise<void> {
  await runCommand("docker", ["rm", "--force", SOURCE_CONTAINER], {
    cwd: dockerDir,
  });
}

/** Wait until mongod answers a ping; it only listens once its files are open. */
async function waitForSource(dockerDir: string): Promise<void> {
  let lastError: unknown;
  for (let attempt = 0; attempt < SOURCE_READY_ATTEMPTS; attempt++) {
    try {
      await runCommand(
        "docker",
        [
          "exec",
          SOURCE_CONTAINER,
          "mongosh",
          "--quiet",
          "--eval",
          "db.adminCommand({ ping: 1 })",
        ],
        { cwd: dockerDir },
      );
      return;
    } catch (e) {
      lastError = e;
      await delay(SOURCE_READY_INTERVAL_MS);
    }
  }
  const { stdout } = await execa("docker", [
    "logs",
    "--tail",
    String(SOURCE_LOG_TAIL_LINES),
    SOURCE_CONTAINER,
  ]);
  throw new Error(
    `the old MongoDB data didn't open within ${SOURCE_READY_ATTEMPTS}s (${(lastError as Error).message.split("\n")[0]}). Its last log lines:\n${stdout}`,
  );
}
