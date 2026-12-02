import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { describe, expect, it } from "vitest";
import { parseEnvFileValues } from "../../src/lib/env-writer.js";
import {
  collectMachineSecrets,
  ensureApiMachineSecrets,
  generateMachineSecret,
  parseAssignedEnvKeys,
} from "../../src/lib/machine-secrets.js";

const HEX_SECRET = /^[0-9a-f]{64}$/;
// Fernet.generate_key(): 32 random bytes as padded url-safe base64, what the API's key ring decodes.
const FERNET_KEY = /^[A-Za-z0-9_-]{43}=$/;

describe("generateMachineSecret", () => {
  it("returns 64 hex chars (openssl rand -hex 32 equivalent)", () => {
    const secret = generateMachineSecret();
    expect(secret).toMatch(/^[0-9a-f]{64}$/);
  });

  it("generates distinct values", () => {
    const seen = new Set(
      Array.from({ length: 50 }, () => generateMachineSecret()),
    );
    expect(seen.size).toBe(50);
  });
});

describe("parseAssignedEnvKeys", () => {
  it("returns keys with non-empty values", () => {
    const content = [
      "# comment",
      "",
      "AGENT_SECRET=abc123",
      'BOT_SESSION_TOKEN_SECRET="quoted"',
      "EMPTY_VAR=",
      "NOT_AN_ASSIGNMENT",
      "=NO_KEY",
    ].join("\n");
    expect(parseAssignedEnvKeys(content)).toEqual(
      new Set(["AGENT_SECRET", "BOT_SESSION_TOKEN_SECRET"]),
    );
  });

  it("returns empty set for null or empty content", () => {
    expect(parseAssignedEnvKeys(null).size).toBe(0);
    expect(parseAssignedEnvKeys("").size).toBe(0);
  });
});

describe("collectMachineSecrets", () => {
  it("generates every secret, the instance secret included, on a fresh install", () => {
    const secrets = collectMachineSecrets(null);
    expect(Object.keys(secrets).sort()).toEqual([
      "AGENT_SECRET",
      "BOT_SESSION_TOKEN_SECRET",
      "EMAIL_UNSUBSCRIBE_SECRET",
      "GAIA_BOT_API_KEY",
      "INSTANCE_SECRET",
      "CREDENTIAL_ENCRYPTION_KEY",
      "SANDBOX_EXECUTE_TOKEN_SECRET",
      "SHARE_GRANT_SECRET",
    ]);
    const { CREDENTIAL_ENCRYPTION_KEY: credentialKey, ...hexSecrets } = secrets;
    for (const value of Object.values(hexSecrets)) {
      expect(value).toMatch(HEX_SECRET);
    }
    expect(credentialKey).toMatch(FERNET_KEY);
    expect(Buffer.from(credentialKey ?? "", "base64url")).toHaveLength(32);
  });

  it("merge-don't-clobber: preserves pre-existing secrets", () => {
    const existing = [
      "ENV=selfhost",
      "AGENT_SECRET=existing-agent-secret",
      "BOT_SESSION_TOKEN_SECRET=existing-bot-secret",
      "SHARE_GRANT_SECRET=existing-share-secret",
      "GAIA_BOT_API_KEY=existing-bot-api-key",
    ].join("\n");

    const secrets = collectMachineSecrets(existing);

    // Only the missing ones are generated.
    expect(Object.keys(secrets)).toEqual([
      "EMAIL_UNSUBSCRIBE_SECRET",
      "SANDBOX_EXECUTE_TOKEN_SECRET",
      "CREDENTIAL_ENCRYPTION_KEY",
    ]);
    expect(secrets.EMAIL_UNSUBSCRIBE_SECRET).toMatch(HEX_SECRET);
    expect(secrets.CREDENTIAL_ENCRYPTION_KEY).toMatch(FERNET_KEY);
  });

  it("never adds an instance secret to an existing install's .env", () => {
    const secrets = collectMachineSecrets("ENV=selfhost\n");
    expect(secrets).not.toHaveProperty("INSTANCE_SECRET");
  });

  it("keeps an install's key under its old name instead of generating a second one", () => {
    const secrets = collectMachineSecrets(
      "MCP_ENCRYPTION_KEY=already-sealed-under-me\n",
    );
    expect(secrets).not.toHaveProperty("CREDENTIAL_ENCRYPTION_KEY");
  });

  it("treats blank values as missing and completes them", () => {
    const existing = 'AGENT_SECRET=\nBOT_SESSION_TOKEN_SECRET=""\n';
    const secrets = collectMachineSecrets(existing);
    // Both blank entries count as missing; the others were never present.
    expect(Object.keys(secrets).sort()).toEqual([
      "AGENT_SECRET",
      "BOT_SESSION_TOKEN_SECRET",
      "CREDENTIAL_ENCRYPTION_KEY",
      "EMAIL_UNSUBSCRIBE_SECRET",
      "GAIA_BOT_API_KEY",
      "SANDBOX_EXECUTE_TOKEN_SECRET",
      "SHARE_GRANT_SECRET",
    ]);
  });
});

describe("ensureApiMachineSecrets", () => {
  it("gives an install a secret its release needs, keeping every value it has", () => {
    const repoPath = fs.mkdtempSync(path.join(os.tmpdir(), "gaia-secrets-"));
    const apiDir = path.join(repoPath, "apps", "api");
    fs.mkdirSync(apiDir, { recursive: true });
    const { CREDENTIAL_ENCRYPTION_KEY: _absent, ...existing } =
      collectMachineSecrets(null);
    fs.writeFileSync(
      path.join(apiDir, ".env"),
      Object.entries({ ENV: "selfhost", ...existing })
        .map(([key, value]) => `${key}=${value}`)
        .join("\n"),
    );

    ensureApiMachineSecrets(repoPath);

    const written = parseEnvFileValues(
      fs.readFileSync(path.join(apiDir, ".env"), "utf-8"),
    );
    expect(written).toMatchObject({ ENV: "selfhost", ...existing });
    expect(written.CREDENTIAL_ENCRYPTION_KEY).toMatch(FERNET_KEY);
  });
});
