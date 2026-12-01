/**
 * Machine-local secrets for self-hosted instances.
 *
 * A self-host install must boot with AGENT_SECRET / BOT_SESSION_TOKEN_SECRET /
 * EMAIL_UNSUBSCRIBE_SECRET set, file sharing needs SHARE_GRANT_SECRET, the
 * chat bots authenticate with GAIA_BOT_API_KEY and coding-agent runs report
 * back with tokens signed by SANDBOX_EXECUTE_TOKEN_SECRET, and every stored
 * MCP token or connector credential is sealed under CREDENTIAL_ENCRYPTION_KEY, but
 * asking users to invent random strings is hostile UX. The CLI generates them
 * once (crypto.randomBytes, hex-encoded, openssl-rand-hex-32 equivalent; a
 * Fernet key for the names in fernetKeys, which the API decodes as 32 bytes of
 * url-safe base64) and merges them into
 * apps/api/.env with merge-don't-clobber semantics: values already present in
 * an existing .env are kept untouched, only missing ones are generated.
 *
 * INSTANCE_SECRET (the key that encrypts stored provider credentials) is
 * generated on a fresh install only: an install that already has a .env may
 * have encrypted credentials under a database-held secret, and a new env value
 * would override it and make them unreadable.
 *
 * The web-server secrets (INTERNAL_API_TOKEN) are read by the API and the web
 * app's server alike, so they go in the compose env file both containers get.
 * @module lib/machine-secrets
 */

import * as crypto from "node:crypto";
import * as fs from "node:fs";
import * as path from "node:path";
import {
  addMissingDockerComposeEnvValues,
  parseEnvFileValues,
  writeEnvFile,
} from "./env-writer.js";
import { apiEnvPath } from "./install-root.js";
// Also read by scripts/ci/lib/deploy_templates.py, which gives every one-click template these secrets.
import machineSecrets from "./machine-secrets.json";

/** Env vars the CLI owns generating for self-host installs. */
const MACHINE_SECRET_VARS = machineSecrets.always;

/** Keeps the credential-encryption key out of the database it protects. */
const FRESH_INSTALL_SECRET_VARS = machineSecrets.freshInstallOnly;

/** Shared by the API and the web app's server, so they live in the compose env file both read. */
const WEB_SERVER_SECRET_VARS = machineSecrets.webServer;

/** Secrets the API reads as a Fernet key rather than as an opaque string. */
const FERNET_KEY_VARS = new Set(machineSecrets.fernetKeys);

/** The name an install written before a rename still holds its value under; it counts as assigned. */
const RENAMED_FROM: Record<string, string> = machineSecrets.renamedFrom;

const SECRET_BYTES = 32;

/** Generate one machine secret (64 hex chars, ~openssl rand -hex 32). */
export function generateMachineSecret(): string {
  return crypto.randomBytes(SECRET_BYTES).toString("hex");
}

/** Generate a key as Fernet.generate_key() does: 32 random bytes, url-safe base64 with its padding. */
function generateFernetKey(): string {
  return crypto
    .randomBytes(SECRET_BYTES)
    .toString("base64")
    .replace(/\+/g, "-")
    .replace(/\//g, "_");
}

function generateSecretFor(name: string): string {
  return FERNET_KEY_VARS.has(name)
    ? generateFernetKey()
    : generateMachineSecret();
}

/**
 * Extract the set of variable names that already have a non-empty value in a
 * raw `.env` file body. Blank values count as missing so a half-written file
 * gets completed instead of trusted. (Delegates to the canonical parser.)
 */
export function parseAssignedEnvKeys(content: string | null): Set<string> {
  return new Set(Object.keys(parseEnvFileValues(content)));
}

/**
 * Compute the machine-secret values to write for an install.
 *
 * Merge-don't-clobber: secrets already assigned in `existingEnvContent` are
 * preserved verbatim (regenerating would invalidate sessions/tokens signed
 * with them); only the missing ones are freshly generated. On a fresh
 * install (no existing .env) every secret is generated.
 */
export function collectMachineSecrets(
  existingEnvContent: string | null,
): Record<string, string> {
  const assigned = parseAssignedEnvKeys(existingEnvContent);
  const secrets: Record<string, string> = {};
  const names =
    existingEnvContent === null
      ? [...MACHINE_SECRET_VARS, ...FRESH_INSTALL_SECRET_VARS]
      : MACHINE_SECRET_VARS;
  for (const name of names) {
    if (!assigned.has(name) && !assigned.has(RENAMED_FROM[name] ?? "")) {
      secrets[name] = generateSecretFor(name);
    }
  }
  return secrets;
}

/**
 * Give an install's apps/api/.env every machine secret it has no value for,
 * keeping the ones it has: a release can require a secret an older `gaia up`
 * never wrote, and the API refuses to boot without it.
 */
export function ensureApiMachineSecrets(repoPath: string): void {
  const envPath = apiEnvPath(repoPath);
  const content = fs.readFileSync(envPath, "utf-8");
  const missing = collectMachineSecrets(content);
  if (Object.keys(missing).length === 0) return;
  writeEnvFile(path.dirname(envPath), {
    ...parseEnvFileValues(content),
    ...missing,
  });
}

/**
 * Give a self-host install's compose env file every web-server secret it has
 * no value for, keeping the ones it has. Without INTERNAL_API_TOKEN the API
 * counts every visitor of a server-rendered page as the web container.
 */
export function ensureWebServerSecrets(repoRoot: string): void {
  addMissingDockerComposeEnvValues(
    repoRoot,
    Object.fromEntries(
      WEB_SERVER_SECRET_VARS.map((name) => [name, generateMachineSecret()]),
    ),
  );
}
