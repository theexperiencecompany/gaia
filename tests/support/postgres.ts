import { execFileSync } from "node:child_process";

/**
 * The database the API under test reads: the `POSTGRES_URL` the API itself
 * boots with (`wt:env` writes it per worktree; CI's test services export it).
 */
function postgresUrl(): string {
  const { POSTGRES_URL } = process.env;
  if (POSTGRES_URL) return POSTGRES_URL;
  throw new Error(
    "Cannot tell which Postgres database the API uses. In a worktree run `mise run wt:env` (it writes POSTGRES_URL); CI exports it from the test services.",
  );
}

/**
 * Run one SQL script against that database and return its trimmed stdout.
 * Values reach the script as psql variables (`:'name'` is a quoted literal),
 * never interpolated into the text.
 */
export function psql(
  sql: string,
  variables: Record<string, string> = {},
): string {
  const assignments = Object.entries(variables).flatMap(([name, value]) => [
    "-v",
    `${name}=${value}`,
  ]);
  return execFileSync(
    "psql",
    [postgresUrl(), "-v", "ON_ERROR_STOP=1", "-At", ...assignments],
    { input: sql, encoding: "utf8" },
  ).trim();
}

/** The rows a SELECT returns, as objects keyed by column name. */
export function psqlRows<Row>(
  select: string,
  variables: Record<string, string> = {},
): Row[] {
  return JSON.parse(
    psql(
      `SELECT coalesce(json_agg(rows), '[]'::json) FROM (${select}) rows`,
      variables,
    ),
  ) as Row[];
}
