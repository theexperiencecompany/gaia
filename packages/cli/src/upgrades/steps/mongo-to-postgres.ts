/**
 * Move an install's data from the MongoDB volume a release before PostgreSQL
 * left behind into the stack's PostgreSQL.
 *
 * A temporary MongoDB container opens the old volume on the compose network and
 * TOOL_IMAGE, the last build that knew both databases, creates its own tables in
 * PostgreSQL and runs `db-transfer` (then `db-verify`) against it. This release's
 * migrations take them from there. The container is removed whether that worked
 * or not. The volume is kept.
 *
 * @module upgrades/steps/mongo-to-postgres
 */

import { randomBytes } from "node:crypto";
import * as fs from "node:fs";
import * as path from "node:path";
import { execa } from "execa";
import { runCommand } from "../../lib/child-process.js";
import {
  COMPOSE_PROJECT_BY_MODE,
  dockerVolumeExists,
} from "../../lib/docker.js";
import { delay } from "../../lib/flow-utils.js";
import { homeRelative } from "../../lib/paths.js";
import { readComposeServices } from "../../lib/pull-size.js";
import type { UpgradeInstall, UpgradeStep } from "../upgrades.types.js";

const PROJECT = COMPOSE_PROJECT_BY_MODE.selfhost;

const MONGO_TO_POSTGRES = "mongo-to-postgres";

/** The volume the `mongo` service of a release before PostgreSQL stored everything in. */
export const LEGACY_MONGO_VOLUME = `${PROJECT}_mongo_data`;
/** The compose service that held it: while an install's release still has one, its server reads that volume. */
const LEGACY_MONGO_SERVICE = "mongo";

/** The MongoDB release that wrote the volume; a newer major could refuse its files. */
export const SOURCE_IMAGE = "mongo:8.3.13";
export const SOURCE_CONTAINER = `${PROJECT}-mongo-source`;
const COMPOSE_NETWORK = `${PROJECT}_gaia_network`;

/** db-transfer refuses a source login that is not read-only, so it reads as this user. */
const READER_USER = "gaia-migrate";
const READER_PASSWORD_ENV = "GAIA_MIGRATE_READER_PASSWORD";
export const SOURCE_URI_ENV = "MIGRATION_SOURCE_MONGO_URI";

/** The stack service whose settings (POSTGRES_URL) the tools run with, in TOOL_IMAGE. */
export const TOOL_SERVICE = "migrate";
const TOOL_REPOSITORY = "ghcr.io/theexperiencecompany/gaia";
/** Built from 8a0014f20 for amd64 and arm64: the tools left with the tables they loaded. */
const TOOL_VERSION = "2612.22.8a0014f";
export const TOOL_IMAGE = `${TOOL_REPOSITORY}:${TOOL_VERSION}`;

/** The transfer and verify reports, on the host under the install and in the tool's container. */
const REPORTS_DIR = "upgrade-reports";
const CONTAINER_REPORTS = "/var/lib/gaia/upgrade-report";
const TRANSFER_REPORT = "transfer-report.json";
const VERIFY_REPORT = "verify-report.json";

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

function reportsDir(install: UpgradeInstall): string {
  return path.join(install.repoPath, REPORTS_DIR, MONGO_TO_POSTGRES);
}

async function composeRunsMongo(install: UpgradeInstall): Promise<boolean> {
  const services = await readComposeServices(
    install.dockerDir,
    install.composeArgs,
    undefined,
  );
  return LEGACY_MONGO_SERVICE in services;
}

/** Run one command in TOOL_IMAGE, which reads the old data through `sourceUri`. */
async function runTool(
  install: UpgradeInstall,
  sourceUri: string,
  command: string[],
): Promise<void> {
  const reports = reportsDir(install);
  fs.mkdirSync(reports, { recursive: true });
  // The tool runs as the image's own user, whatever owns the install on the host.
  fs.chmodSync(reports, 0o777); // NOSONAR typescript:S2612 — the image user's uid is unknown here; the folder holds only this run's reports
  await runCommand(
    "docker",
    [
      "compose",
      ...install.composeArgs,
      "run",
      "--rm",
      "--no-deps",
      "-e",
      SOURCE_URI_ENV,
      "-v",
      `${reports}:${CONTAINER_REPORTS}`,
      TOOL_SERVICE,
      ...command,
    ],
    {
      cwd: install.dockerDir,
      env: {
        [SOURCE_URI_ENV]: sourceUri,
        GAIA_API_IMAGE: TOOL_REPOSITORY,
        GAIA_VERSION: TOOL_VERSION,
      },
    },
  );
}

/** Run `work` while a temporary MongoDB serves the old volume; the container is always removed. */
async function withSourceContainer(
  install: UpgradeInstall,
  work: (sourceUri: string) => Promise<void>,
): Promise<void> {
  const { dockerDir } = install;
  const password = randomBytes(24).toString("hex");
  // The old release's MongoDB, or a container an interrupted run left, would hold the volume's lock.
  await stopLegacyMongo(dockerDir);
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
    await work(
      `mongodb://${READER_USER}:${password}@${SOURCE_CONTAINER}:27017/?authSource=admin`,
    );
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

/** Stop the old release's own MongoDB: swapping in this release's files leaves it running, with no service left to name it. */
async function stopLegacyMongo(dockerDir: string): Promise<void> {
  const { stdout } = await execa(
    "docker",
    [
      "ps",
      "--quiet",
      "--filter",
      `label=com.docker.compose.project=${PROJECT}`,
      "--filter",
      `label=com.docker.compose.service=${LEGACY_MONGO_SERVICE}`,
    ],
    { cwd: dockerDir },
  );
  const running = stdout.split("\n").filter(Boolean);
  if (running.length > 0) {
    await runCommand("docker", ["stop", ...running], { cwd: dockerDir });
  }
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

export const mongoToPostgres: UpgradeStep = {
  id: MONGO_TO_POSTGRES,
  label: "Moving your data from MongoDB into PostgreSQL",
  needed: async (install) =>
    (await dockerVolumeExists(LEGACY_MONGO_VOLUME)) &&
    !(await composeRunsMongo(install)),
  runsBeforeSchema: true,
  // db-transfer clears every table it loads first, so a rerun starts clean.
  run: async (install) => {
    // Pulled first: an install built from source would build a missing image from this release's code.
    await runCommand("docker", ["pull", TOOL_IMAGE], {
      cwd: install.dockerDir,
    });
    await withSourceContainer(install, async (uri) => {
      await runTool(install, uri, ["python", "-m", "scripts.migrate_schema"]);
      await runTool(install, uri, [
        "db-transfer",
        "--report",
        `${CONTAINER_REPORTS}/${TRANSFER_REPORT}`,
      ]);
    });
  },
  verify: (install) =>
    withSourceContainer(install, async (uri) => {
      try {
        await runTool(install, uri, [
          "db-verify",
          "--transfer-report",
          `${CONTAINER_REPORTS}/${TRANSFER_REPORT}`,
          "--report",
          `${CONTAINER_REPORTS}/${VERIFY_REPORT}`,
        ]);
      } catch (e) {
        throw new Error(
          `PostgreSQL doesn't hold exactly what MongoDB did: ${(e as Error).message}\nThe differences are listed in ${homeRelative(path.join(reportsDir(install), VERIFY_REPORT))}`,
        );
      }
    }),
};
