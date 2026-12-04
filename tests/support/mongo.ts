import { execFileSync } from "node:child_process";

/** The database the dev stack and the tests share. */
const MONGO_URI =
  process.env.E2E_MONGO_URI ??
  `mongodb://localhost:27017/${process.env.MONGO_DB_NAME ?? "GAIA"}`;

/** Run one script against that database; the trimmed stdout is the script's `print`. */
export function mongosh(script: string): string {
  return execFileSync("mongosh", [MONGO_URI, "--quiet", "--eval", script], {
    encoding: "utf8",
  }).trim();
}
