/**
 * Which data upgrade steps an install has applied, kept in its own PostgreSQL
 * (the upgrade_steps table) so the record travels with the data: through an
 * uninstall that keeps the volumes, and back with any restored backup.
 * @module upgrades/record
 */

import { execa } from "execa";
import type { UpgradeInstall } from "./upgrades.types.js";

/** One applied step, as its row stores it. */
export interface AppliedUpgrade {
  appliedAt: string;
  release: string;
}

const DATABASE_SERVICE = "postgres";
const PSQL = ["psql", "-U", "postgres", "-d", "langgraph", "-X", "-A", "-t"];
const PSQL_STRICT = ["-v", "ON_ERROR_STOP=1"];

const READ_APPLIED = `SELECT coalesce(json_object_agg(id, json_build_object('appliedAt', applied_at, 'release', release)), '{}')
FROM upgrade_steps`;
const TABLE_EXISTS = "SELECT to_regclass('public.upgrade_steps') IS NOT NULL";
const RECORD_APPLIED =
  "INSERT INTO upgrade_steps (id, applied_at, release) VALUES (:'id', now(), :'release');";

/** Run SQL in the install's PostgreSQL container; psql variables are argv, the SQL is stdin. */
async function psql(
  install: UpgradeInstall,
  sql: string,
  variables: Record<string, string> = {},
): Promise<string> {
  const { stdout } = await execa(
    "docker",
    [
      "compose",
      ...install.composeArgs,
      "exec",
      "-T",
      DATABASE_SERVICE,
      ...PSQL,
      ...PSQL_STRICT,
      ...Object.entries(variables).flatMap(([name, value]) => [
        "-v",
        `${name}=${value}`,
      ]),
    ],
    { cwd: install.dockerDir, input: sql },
  );
  return stdout.trim();
}

/** Start the install's PostgreSQL (a no-op when it runs) and wait until it answers. */
async function startDatabase(install: UpgradeInstall): Promise<void> {
  await execa(
    "docker",
    ["compose", ...install.composeArgs, "up", "-d", "--wait", DATABASE_SERVICE],
    { cwd: install.dockerDir },
  );
}

/** The applied steps by id, starting PostgreSQL if needed; none when the schema predates the table (an older release or backup). */
export async function readAppliedUpgrades(
  install: UpgradeInstall,
): Promise<Record<string, AppliedUpgrade>> {
  await startDatabase(install);
  if ((await psql(install, TABLE_EXISTS)) !== "t") return {};
  return JSON.parse(await psql(install, READ_APPLIED)) as Record<
    string,
    AppliedUpgrade
  >;
}

export async function recordAppliedUpgrade(
  install: UpgradeInstall,
  id: string,
): Promise<void> {
  await psql(install, RECORD_APPLIED, { id, release: install.version });
}
