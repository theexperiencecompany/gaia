import { execFileSync } from "node:child_process";

const LOCAL_MONGO_URL = "mongodb://localhost:27017";

/**
 * The database the API under test reads: CI hands it over whole as E2E_MONGO_URI
 * (sim-stack.sh); a local run takes MONGO_DB_NAME, the variable the API reads and
 * `wt:env` sets per worktree.
 */
function mongoUri(): string {
  const { E2E_MONGO_URI, MONGO_DB_NAME } = process.env;
  if (E2E_MONGO_URI) return E2E_MONGO_URI;
  if (MONGO_DB_NAME) return `${LOCAL_MONGO_URL}/${MONGO_DB_NAME}`;
  throw new Error(
    "Cannot tell which Mongo database the API uses. In a worktree run `mise run wt:env` (it writes MONGO_DB_NAME); in the main checkout set MONGO_DB_NAME=GAIA (the API default); CI sets E2E_MONGO_URI.",
  );
}

/** Run one script against that database; the trimmed stdout is the script's `print`. */
export function mongosh(script: string): string {
  return execFileSync("mongosh", [mongoUri(), "--quiet", "--eval", script], {
    encoding: "utf8",
  }).trim();
}
